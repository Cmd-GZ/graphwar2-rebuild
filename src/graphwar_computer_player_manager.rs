//! 电脑玩家管理器。Linux 2.0.60 的构造器 `0x47a720` 依次订阅 Tick、
//! TurnInfo、EntityRemoved。`0x47a6e0` / `0x47a6c0` / `0x47a700` 升级弱引用。
//!
//! **观测**（`tools/computer_player_oracle.py`）。BotAdded 在远端处理器中调用
//! `add_computer_player`（`0x478fc0`）。表键是玩家 ID。移除玩家会丢弃其接收端，
//! 移除同一玩家的某个士兵不会删除 Bot。没有断线托管订阅。
//!
//! `0x479520` 仅在玩家没有任务时响应 TurnInfo。取走该士兵的旧种群，把障碍
//! 副本、五份数据引用、模式、四个难度参数以及穿障碍标志交给线程。普通模式
//! 调用 `0x51b440`，微分方程模式调用 `0x51d080`。`0x4785f0` 逐个非阻塞收取，
//! 只有收到种群后才能再次调度同一玩家。见 `docs/13-ai.md`。
//!
//! **逐位**只限夹具中记录的请求、模式、可见字段和种群。夹具在标准库建线程处
//! 注入延迟返回值，实际搜索的随机流和耗时另验。Rust 枚举内部布局不作为跨版本 ABI。

use crate::_scaffold::rng::{seed_from_os, ChaCha12};
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::{GraphwarEventQueue, QueuedEvent};
use crate::graphwar_function_evolutionator::{
    GraphwarFunctionEvolutionator, Individual, Params, VarMode,
};
use crate::graphwar_function_manager::{GraphwarFunctionData, GraphwarFunctionManager};
use crate::graphwar_life_manager::{GraphwarLifeData, LifeState};
use crate::graphwar_mode_manager::{FunctionMode, GraphwarModeManager};
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
use crate::graphwar_plane_pos_manager::{GraphwarPlanePosData, GraphwarPlanePosManager};
use crate::graphwar_team_manager::{GraphwarTeam, GraphwarTeamManager};
use crate::graphwar_turn_manager::{GraphwarTurnData, GraphwarTurnManager};
use crate::weak_caller::WeakCaller;
use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::{Rc, Weak};
use std::sync::{
    mpsc::{self, Receiver, Sender},
    Arc, Mutex,
};
use std::thread::JoinHandle;

/// `graphwar_computer_player_manager` 订阅的三条事件（名字, 名字字节数）。
///
/// 长度就是 `strlen`；反编译里是 `0xa` / `0xf` / `0x14`。
pub const SUBSCRIBED_EVENTS: [(&str, usize); 3] = [
    ("tick_event", 10),
    ("turn_info_event", 15),
    ("entity_removed_event", 20),
];

/// `turn_info_event` 的判别值。
pub const EVENT_TURN_INFO: u8 = 43;
/// `entity_removed_event` 的判别值。
pub const EVENT_ENTITY_REMOVED: u8 = 14;
/// `bot_added_event` 的判别值——**唯一**的建档入口。
pub const EVENT_BOT_ADDED: u8 = 10;

/// `turn_info_event` 的 tag 字面量（`handle_turn_info_event` 断言它）。
pub const TAG_TURN_INFO: u64 = 0x8000_0000_0000_002b;
/// `entity_removed_event` 的 tag 字面量。
pub const TAG_ENTITY_REMOVED: u64 = 0x8000_0000_0000_000e;

/// `BotData` 里那个"可以开始算"的状态值（观测：`state == 3` 才放行）。
///
/// 写入点：`0x478fe3`（建档时 `mov qword [rsp+0x10],3` → 搬进 `BotData+0x00`）、
/// `0x47864f`（`handle_tick` 收尾 `mov qword [r15],3`）、`0x478ef9`（panic 路径复位）。
pub const BOT_STATE_READY: i32 = 3;

/// "已经 spawn、线程还没收"的状态（**观测**，任务 79）。
///
/// `handle_turn_info_event` 过了门、`thread::spawn`（`0x479da4 call 0x438d20`）之后
/// 立刻写 `BotData+0x00 = 1`：`0x479dfa mov qword [r14-0x70],rbx`，其中
/// `rbx = [rsp+0xa8] = 1`（`0x4796f9`）。运行时抓到的完整轨迹是
/// **3 → 1 →（25 s 后）3**：`handle_tick` 的 `0x47864f` 把它写回 3。
pub const BOT_STATE_RUNNING: i32 = 1;

/// 每槽个体数（`add_computer_player` 的第 4 个实参是常数 5）。
///
/// `docs/13-ai.md` §4：字面量 5 = 每槽个体数（1 克隆 + 4 工厂子代），
/// 精英率是 `1/5`。
pub const PER_SLOT_INDIVIDUALS: u32 = 5;

/// 名字池（`.data.rel.ro 0x959cd8` 的 **10 项**，逐项读出来的原文，顺序即池序）。
pub const BOT_NAMES: [&str; 10] = [
    "Deep Thought",
    "HAL",
    "Skynet",
    "Agent Smith",
    "Multivac",
    "Deep Blue",
    "Cleverbot",
    "Alpha Zordon",
    "Wolfram",
    "ChatGPT",
];

/// Bot 脸的固定字面量。
pub const BOT_FACE: &str = "no_face";
/// Bot 帽子的固定字面量。
pub const BOT_HAT: &str = "no_hat";

/// 六档难度的分界（`level` 的**闭区间上界**）。
///
/// 最后一档没有上界；这五个数等于 `docs/13-ai.md` §1 的"代数"列 + 1。
pub const LEVEL_BOUNDS: [u32; 5] = [3, 10, 25, 100, 250];

/// 六档的精英数（`= 种群/5`，`docs/13-ai.md` §1 的"种群"列除以 5）。
pub const ELITE_PER_TIER: [u32; 6] = [10, 20, 30, 40, 50, 50];

/// 六档的 `limit`（复杂度上限）——**调用点直接读到的**。
///
/// `0x3e45c7` 一带：`level < 101 ⇒ r9d = 15`；`101..250 ⇒ 25`；`>= 251 ⇒ 200`；
/// 相邻块里 `level < 4 ⇒ 5`、`11..25 ⇒ 10`。与 `docs/13-ai.md` §1 的 `limit` 列
/// （`5 / 5 / 10 / 15 / 25 / 200`）**逐值一致**。
pub const LIMIT_PER_TIER: [u32; 6] = [5, 5, 10, 15, 25, 200];

/// 六档的皮肤名（与 `res://skins/bot_N.svg` 对得上）。
pub const SKIN_PER_TIER: [&str; 6] = ["bot_0", "bot_1", "bot_2", "bot_3", "bot_4", "bot_5"];

/// `level` → 档号 `0..=5`（照抄 `0x478fc0` 的链式比较，**顺序不能换**）。
pub const fn tier_for_level(level: u32) -> u8 {
    if level < 4 {
        0
    } else if level < 11 {
        1
    } else if level < 26 {
        2
    } else if level < 101 {
        3
    } else if level < 251 {
        4
    } else {
        5
    }
}

/// `level` → 皮肤名。
pub const fn skin_for_level(level: u32) -> &'static str {
    SKIN_PER_TIER[tier_for_level(level) as usize]
}

/// `level` → 精英数（调用点 `0x3e28xx` 的 `case 10` 里那张链）。
///
/// 与 [`ELITE_PER_TIER`] 逐值相同；单独写一遍是为了让"调用点算一次、
/// 建档时用一次"这个**两处各算一次**的形状留在代码里。
pub const fn elite_for_level(level: u32) -> u32 {
    if level < 4 {
        10
    } else if level < 11 {
        20
    } else if level < 26 {
        30
    } else if level < 101 {
        40
    } else {
        50
    }
}

/// `level` → `limit`（复杂度上限）。
pub const fn limit_for_level(level: u32) -> u32 {
    LIMIT_PER_TIER[tier_for_level(level) as usize]
}

/// 名字池取名字。`index` 就是那个随机数（二进制里是 `% 10 * 16` 的索引）。
///
/// 超出范围时回绕，而不是 panic——调用方本来就该先取模。
pub const fn bot_name(index: u64) -> &'static str {
    BOT_NAMES[(index % 10) as usize]
}

/// 一个 Bot 的身份档案（建档时一次性决定，之后不变）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BotProfile {
    /// 随机名（[`BOT_NAMES`] 之一）。
    pub name: &'static str,
    /// 按难度档取的皮肤（[`SKIN_PER_TIER`]）。
    pub skin: &'static str,
    /// 恒为 [`BOT_FACE`]。
    pub face: &'static str,
    /// 恒为 [`BOT_HAT`]。
    pub hat: &'static str,
}

impl BotProfile {
    /// 照抄 `add_computer_player`：名字来自**随机数**，皮肤来自 `level`，
    /// 脸/帽是常量。
    ///
    /// `name_index` 就是那次取模之前的随机数，传进来便于复现与测试。
    pub const fn new(level: u32, name_index: u64) -> Self {
        Self {
            name: bot_name(name_index),
            skin: skin_for_level(level),
            face: BOT_FACE,
            hat: BOT_HAT,
        }
    }
}

/// `bot_added_event` 落到 `add_computer_player` 之后要写进 `BotData` 的两组数。
///
/// 注：字段名 `connection_id` 为历史兼容保留，实际语义与原版一致为该 Bot 的 **`player_id`**
/// （见 `handle_server_remote_event` 的 `BotAdded` 臂）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct NewBot {
    /// 历史兼容字段名；实际语义为该 Bot 的 `player_id`（同时是 Bot 表的键）。
    pub connection_id: u32,
    /// 原始难度参数（= "最多跑几代"）。
    pub level: u32,
    /// 精英数（`= 种群/5`）。
    pub elite_count: u32,
    /// 每槽个体数，恒为 5。
    pub per_slot_individuals: u32,
    /// 复杂度上限（`limit`）。
    pub limit: u32,
}

impl NewBot {
    /// 复刻调用点：`level` 进，其余两个表算出来（首参为该 Bot 的 `player_id`）。
    pub const fn from_level(player_id: u32, level: u32) -> Self {
        Self {
            connection_id: player_id,
            level,
            elite_count: elite_for_level(level),
            per_slot_individuals: PER_SLOT_INDIVIDUALS,
            limit: limit_for_level(level),
        }
    }

    /// 使用显式五参数（对应原版 `add_computer_player(player_id, level, elite_count, 5, limit)`）构造。
    pub const fn with_params(
        player_id: u32,
        level: u32,
        elite_count: u32,
        per_slot_individuals: u32,
        limit: u32,
    ) -> Self {
        Self {
            connection_id: player_id,
            level,
            elite_count,
            per_slot_individuals,
            limit,
        }
    }

    /// 返回该 Bot 的真实键 `player_id`。
    pub const fn player_id(&self) -> u32 {
        self.connection_id
    }

    /// 档号。
    pub const fn tier(&self) -> u8 {
        tier_for_level(self.level)
    }
}

/// 一条要广播出去的身份事件。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BotEvent {
    /// `name_request_event`（59）：`{ name, player_id }`。
    NameRequest { player_id: u32, name: &'static str },
    /// `skin_graphics_request_event`（50）。
    SkinGraphicsRequest {
        player_id: u32,
        graphics: &'static str,
    },
    /// `face_graphics_request_event`（52）。
    FaceGraphicsRequest {
        player_id: u32,
        graphics: &'static str,
    },
    /// `hat_graphics_request_event`（54）。
    HatGraphicsRequest {
        player_id: u32,
        graphics: &'static str,
    },
    /// `rank_request_event`（66）。
    RankRequest { player_id: u32 },
}

impl BotEvent {
    /// 线上 tag 字面量（判别值 | 最高位）。
    pub const fn tag(&self) -> u64 {
        0x8000_0000_0000_0000
            | match self {
                BotEvent::NameRequest { .. } => 59,
                BotEvent::SkinGraphicsRequest { .. } => 50,
                BotEvent::FaceGraphicsRequest { .. } => 52,
                BotEvent::HatGraphicsRequest { .. } => 54,
                BotEvent::RankRequest { .. } => 66,
            }
    }

    /// 判别值（低 8 位）。
    pub const fn discriminant(&self) -> u8 {
        (self.tag() & 0xff) as u8
    }
}

/// 建档时要发的 5 条事件（顺序就是反编译里的发送顺序）。
pub fn add_computer_player_events(connection_id: u32, profile: &BotProfile) -> Vec<BotEvent> {
    vec![
        BotEvent::NameRequest {
            player_id: connection_id,
            name: profile.name,
        },
        BotEvent::SkinGraphicsRequest {
            player_id: connection_id,
            graphics: profile.skin,
        },
        BotEvent::FaceGraphicsRequest {
            player_id: connection_id,
            graphics: profile.face,
        },
        BotEvent::HatGraphicsRequest {
            player_id: connection_id,
            graphics: profile.hat,
        },
        BotEvent::RankRequest {
            player_id: connection_id,
        },
    ]
}

impl From<BotEvent> for QueuedEvent {
    fn from(ev: BotEvent) -> Self {
        match ev {
            BotEvent::NameRequest { player_id, name } => QueuedEvent::NameRequest {
                entity_id: player_id,
                name: name.to_string(),
            },
            BotEvent::SkinGraphicsRequest {
                player_id,
                graphics,
            } => QueuedEvent::SkinGraphicsRequest {
                entity_id: player_id,
                graphics_str: graphics.to_string(),
            },
            BotEvent::FaceGraphicsRequest {
                player_id,
                graphics,
            } => QueuedEvent::FaceGraphicsRequest {
                entity_id: player_id,
                graphics_str: graphics.to_string(),
            },
            BotEvent::HatGraphicsRequest {
                player_id,
                graphics,
            } => QueuedEvent::HatGraphicsRequest {
                entity_id: player_id,
                graphics_str: graphics.to_string(),
            },
            BotEvent::RankRequest { player_id } => QueuedEvent::RankRequest {
                entity_id: player_id,
                rank: None,
            },
        }
    }
}

/// hashbrown 桶的头 8 B 是士兵键及对齐。`+0x50` 对应此结构的 `+0x48`。
#[repr(C)]
#[derive(Debug, Clone, PartialEq)]
pub struct SoldierBotData {
    pub winner: Individual,
    pub population: Vec<Individual>,
    pub through_obstacles: bool,
}

impl SoldierBotData {
    /// 0x4787ed..0x478951。首次只保存首个体的克隆。
    pub(crate) fn first(winner: Individual) -> Self {
        Self { winner, population: Vec::new(), through_obstacles: false }
    }

    pub(crate) fn take_population(&mut self) -> (Vec<Individual>, bool) {
        (std::mem::take(&mut self.population), self.through_obstacles)
    }

    /// 0x4789b3..0x478b26。按格式化文本比较。不同且有净命中、
    /// 零障碍计数才清除，其他不同结果沿用旧标志。
    pub(crate) fn update(&mut self, population: Vec<Individual>) {
        let winner = &population[0];
        // 0x4789b3 与 0x4789dc 各从下标 0 开始。此处重新打印新胜者，
        // 0x478727 生成的那份仍归待发送的 FunctionUpdateRequest。
        let previous = self.winner.function.to_string();
        let current = winner.function.to_string();
        if previous == current {
            self.through_obstacles = true;
        } else if (winner.hits as i32) > 0 && winner.esi == 0 {
            self.through_obstacles = false;
        }
        self.winner = winner.clone();
        self.population = population;
    }
}

/// Linux 的 3 是空槽判别值，1 是已创建的无界通道。使用 Option 表达，
/// 让线程所有权与能否继续思考保持一致。
#[repr(C)]
#[derive(Debug)]
pub struct ThreadData {
    receiver: Receiver<Vec<Individual>>,
    handle: Option<JoinHandle<()>>,
    pub soldier_id: u32,
}

#[cfg(feature = "gdext-bindings")]
impl ThreadData {
    /// 宿主卸载探针需要区分仍在运行的工作线程与尚未被 tick 取走的结果。
    pub(crate) fn worker_is_running(&self) -> bool {
        self.handle.as_ref().is_some_and(|h| !h.is_finished())
    }
}

// The embedding host must outlive work abandoned on disconnect, turn
// cancellation or entity removal. This adds no fields to the native layout.
#[cfg(feature = "gdext-bindings")]
impl Drop for ThreadData {
    fn drop(&mut self) {
        if let Some(handle) = self.handle.take() {
            crate::_scaffold::bot_workers::WORKERS.retire(handle);
        }
    }
}

#[repr(C)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct BotParams {
    pub level: u32,
    pub elite_count: u32,
    pub per_slot_individuals: u32,
    pub limit: u32,
}

impl BotParams {
    pub fn tier(&self) -> u8 {
        tier_for_level(self.level)
    }

    pub fn search(&self, mode: VarMode) -> Params {
        // 0x438796..0x438810 → 0x47a3d3 / 0x47a41e。旧算法只收到 r9d，
        // 0x51e2b3 用它直接比较候选序号。只有普通模式传入每槽个体数。
        let population = match mode {
            VarMode::Normal => self.elite_count.wrapping_mul(self.per_slot_individuals),
            VarMode::DiffEq => self.elite_count,
        };
        Params {
            generations: self.level,
            population,
            per_slot: self.per_slot_individuals,
            limit: self.limit,
        }
    }
}

#[repr(C)]
#[derive(Debug)]
pub struct BotData {
    pub thread: Option<ThreadData>,
    pub soldiers: HashMap<u32, SoldierBotData>,
    pub params: BotParams,
}

impl BotData {
    pub fn new(bot: NewBot) -> Self {
        let NewBot {
            level,
            elite_count,
            per_slot_individuals,
            limit,
            ..
        } = bot;
        Self {
            thread: None,
            soldiers: HashMap::new(),
            params: BotParams {
                level,
                elite_count,
                per_slot_individuals,
                limit,
            },
        }
    }

    pub fn can_think(&self) -> bool {
        self.thread.is_none()
    }

    pub fn state(&self) -> i32 {
        if self.can_think() {
            BOT_STATE_READY
        } else {
            BOT_STATE_RUNNING
        }
    }

    fn remember(&mut self, soldier: u32, population: Vec<Individual>) {
        use std::collections::hash_map::Entry;
        match self.soldiers.entry(soldier) {
            Entry::Vacant(slot) => {
                slot.insert(SoldierBotData::first(population[0].clone()));
            }
            Entry::Occupied(mut slot) => slot.get_mut().update(population),
        }
    }
}

#[repr(C)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TurnInfo {
    pub player_id: u32,
    pub soldier_id: u32,
}

/// `0x479d88` 移入线程的参数块，`0x438780` 解包后交给 `0x47a300`。
#[repr(C)]
pub struct ComputerFunctionThread {
    pub sender: Sender<Vec<Individual>>,
    pub mask: Vec<u8>,
    pub population: Vec<Individual>,
    positions: Arc<Mutex<GraphwarPlanePosData>>,
    life: Arc<Mutex<GraphwarLifeData>>,
    turn_data: Arc<Mutex<GraphwarTurnData>>,
    functions: Arc<Mutex<GraphwarFunctionData>>,
    teams: Arc<Mutex<HashMap<u32, GraphwarTeam>>>,
    pub turn: TurnInfo,
    pub params: BotParams,
    pub mode: VarMode,
    pub through_obstacles: bool,
}

/// 允许对拍器在标准库 spawn 的边界留住发送端，稍后送回原版输入。
pub type Worker = Box<dyn FnMut(ComputerFunctionThread) -> Option<JoinHandle<()>>>;

#[derive(Debug, Default)]
#[repr(C)]
pub struct GraphwarComputerPlayerManager {
    self_weak: Weak<RefCell<Self>>,
    event_queue: Rc<RefCell<GraphwarEventQueue>>,
    container: Weak<RefCell<GraphwarModuleContainer>>,
    bots: HashMap<u32, BotData>,
}

pub type ComputerPlayers = GraphwarComputerPlayerManager;

#[cfg(target_pointer_width = "64")]
const _: () = {
    use std::mem::{offset_of, size_of};
    assert!(size_of::<GraphwarComputerPlayerManager>() == 72);
    assert!(offset_of!(GraphwarComputerPlayerManager, bots) == 24);
    assert!(size_of::<BotData>() == 112);
    assert!(offset_of!(BotData, soldiers) == 48);
    assert!(offset_of!(BotData, params) == 96);
    assert!(offset_of!(ThreadData, soldier_id) == 40);
    assert!(size_of::<SoldierBotData>() == 80);
    assert!(offset_of!(SoldierBotData, through_obstacles) == 72);
    assert!(size_of::<ComputerFunctionThread>() == 136);
    assert!(offset_of!(ComputerFunctionThread, population) == 0x28);
    assert!(offset_of!(ComputerFunctionThread, turn) == 0x68);
    assert!(offset_of!(ComputerFunctionThread, mode) == 0x80);
    assert!(offset_of!(ComputerFunctionThread, through_obstacles) == 0x81);
};

impl GraphwarComputerPlayerManager {
    pub fn new(
        handler: &mut GraphwarEventHandler,
        queue: Rc<RefCell<GraphwarEventQueue>>,
        container: Weak<RefCell<GraphwarModuleContainer>>,
    ) -> Rc<RefCell<Self>> {
        Self::with_worker(
            handler,
            queue,
            container,
            Some(Box::new(|job| Some(std::thread::spawn(move || job.run())))),
        )
    }

    /// 回放只消费已录制的结果，仍须接收实体删除。
    pub fn with_worker(
        handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        container: Weak<RefCell<GraphwarModuleContainer>>,
        worker: Option<Worker>,
    ) -> Rc<RefCell<Self>> {
        let manager = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                self_weak: weak.clone(),
                event_queue,
                container,
                bots: HashMap::new(),
            })
        });
        manager.borrow_mut().subscribe_to_events_event_handler(handler, worker);
        manager
    }

    fn subscribe_to_events_event_handler(
        &mut self,
        handler: &mut GraphwarEventHandler,
        mut worker: Option<Worker>,
    ) {
        let tick = WeakCaller::new(self.self_weak.clone());
        assert!(
            handler.subscribe_to_payload(SUBSCRIBED_EVENTS[0].0, move |event| {
                tick.clone().call(
                    |manager, _| {
                        manager.handle_tick();
                    },
                    event,
                );
            })
        );
        let turn = WeakCaller::new(self.self_weak.clone());
        assert!(
            handler.subscribe_to_payload(SUBSCRIBED_EVENTS[1].0, move |event| {
                if let Some(launch) = worker.as_mut() {
                    turn.clone().call(
                        |manager, event| manager.handle_turn_info_event(event, launch),
                        event,
                    );
                }
            })
        );
        let removed = WeakCaller::new(self.self_weak.clone());
        assert!(
            handler.subscribe_to_payload(SUBSCRIBED_EVENTS[2].0, move |event| {
                removed.clone().call(
                    |manager, event| {
                        let &QueuedEvent::EntityRemoved { entity_id } = event else {
                            panic!("expected EntityRemoved");
                        };
                        manager.handle_entity_removed_event(entity_id);
                    },
                    event,
                );
            })
        );
    }

    /// `0x478fc0`。`0x4790fe` 对 thread_rng 的一个 u64 取模。
    pub fn add_computer_player(&mut self, bot: NewBot) {
        #[cfg(feature = "gdext-bindings")]
        let word = rand::random::<u64>();
        #[cfg(not(feature = "gdext-bindings"))]
        let word = ChaCha12::from_seed(&seed_from_os()).next_u64();
        self.add_with_name_word(bot, word);
    }

    pub fn add_with_name_word(&mut self, bot: NewBot, word: u64) {
        let player = bot.player_id();
        self.bots.insert(player, BotData::new(bot));
        let profile = BotProfile::new(bot.level, word);
        let mut queue = self.event_queue.borrow_mut();
        for event in add_computer_player_events(player, &profile) {
            queue.add_event(QueuedEvent::from(event));
        }
    }

    pub fn add_computer_player_params(
        &mut self,
        player: u32,
        level: u32,
        elite: u32,
        per_slot: u32,
        limit: u32,
    ) {
        self.add_computer_player(NewBot::with_params(player, level, elite, per_slot, limit));
    }

    pub fn is_computer_player(&self, player_id: u32) -> bool {
        self.bots.contains_key(&player_id)
    }

    pub fn handle_entity_removed_event(&mut self, entity_id: u32) -> bool {
        self.bots.remove(&entity_id).is_some()
    }

    pub fn get(&self, player_id: u32) -> Option<&BotData> {
        self.bots.get(&player_id)
    }

    pub fn iter(&self) -> impl Iterator<Item = (u32, &BotData)> {
        self.bots.iter().map(|(&id, data)| (id, data))
    }

    /// 供客户端重连或返回准备界面时撤销对旧结果的接收。
    pub(crate) fn cancel_pending(&mut self) {
        for bot in self.bots.values_mut() {
            bot.thread = None;
        }
    }

    fn module<M: 'static>(&self) -> Rc<RefCell<M>> {
        GraphwarModuleContainer::get_module_wk::<M>(&self.container)
            .expect("missing bot dependency")
    }

    /// `0x479520`。其他玩家可以同时运算，同一玩家只有一个接收端。
    fn handle_turn_info_event(&mut self, event: &QueuedEvent, launch: &mut Worker) {
        let QueuedEvent::TurnInfo {
            player_id,
            soldier_id,
        } = *event
        else {
            panic!()
        };
        if !self.bots.get(&player_id).is_some_and(BotData::can_think) {
            return;
        }
        let turn = TurnInfo {
            player_id,
            soldier_id,
        };
        let mask = self
            .module::<GraphwarObstacleManager>()
            .borrow()
            .data
            .lock()
            .unwrap()
            .get_send_data();
        let positions = self
            .module::<GraphwarPlanePosManager>()
            .borrow()
            .data
            .clone();
        // 0x51eb90 进入工作线程后才克隆表。事件线程只传递共享句柄。
        let life = self.module::<LifeState>().borrow().data.clone();
        let turn_data = self.module::<GraphwarTurnManager>().borrow().data.clone();
        let functions = self
            .module::<GraphwarFunctionManager>()
            .borrow()
            .data
            .clone();
        let teams = self.module::<GraphwarTeamManager>().borrow().data.clone();
        let mode = match self.module::<GraphwarModeManager>().borrow().function_mode {
            FunctionMode::NormalFunction => VarMode::Normal,
            FunctionMode::DiffEqFunction => VarMode::DiffEq,
        };
        self.start_turn(turn, |sender, params, population, through_obstacles| {
            launch(ComputerFunctionThread {
                sender,
                mask,
                population,
                positions,
                life,
                turn_data,
                functions,
                teams,
                turn,
                params,
                mode,
                through_obstacles,
            })
        });
    }

    /// `0x479bba..0x479da4`。只移走旧种群，比较文本需要保留 winner。
    pub fn start_turn(
        &mut self,
        turn: TurnInfo,
        launch: impl FnOnce(
            Sender<Vec<Individual>>,
            BotParams,
            Vec<Individual>,
            bool,
        ) -> Option<JoinHandle<()>>,
    ) -> bool {
        let Some(bot) = self.bots.get_mut(&turn.player_id).filter(|b| b.can_think()) else {
            return false;
        };
        let (sender, receiver) = mpsc::channel();
        let (population, through) = bot
            .soldiers
            .get_mut(&turn.soldier_id)
            .map(SoldierBotData::take_population)
            .unwrap_or_default();
        let handle = launch(sender, bot.params, population, through);
        bot.thread = Some(ThreadData {
            receiver,
            handle,
            soldier_id: turn.soldier_id,
        });
        true
    }

    /// `0x4785f0`。try_recv 返回 Err 时保留任务。成功时第一个体直接决定发送文本。
    pub fn handle_tick(&mut self) -> Vec<u32> {
        let mut completed = Vec::new();
        for (&player_id, bot) in &mut self.bots {
            let Some(thread) = bot.thread.as_ref() else {
                continue;
            };
            let Ok(population) = thread.receiver.try_recv() else {
                continue;
            };
            let soldier = thread.soldier_id;
            // 0x4786fb → 0x478e84。原版第 221 行在这里对首个体调用 unwrap。
            let winner = population.first().unwrap();
            let function = winner.function.to_string();
            bot.remember(soldier, population);
            {
                let mut queue = self.event_queue.borrow_mut();
                queue.add_event(QueuedEvent::FunctionUpdateRequest {
                    player_id,
                    function,
                });
                queue.add_event(QueuedEvent::FunctionFireRequest { player_id });
            }
            if let Some(handle) = bot.thread.take().unwrap().handle.take() {
                handle.join().unwrap();
            }
            completed.push(player_id);
        }
        completed
    }

    pub fn ready_count(&self) -> usize {
        self.bots.values().filter(|b| b.can_think()).count()
    }

    pub fn len(&self) -> usize {
        self.bots.len()
    }

    pub fn is_empty(&self) -> bool {
        self.bots.is_empty()
    }
}

#[cfg(not(feature = "gdext-bindings"))]
fn search_clock() -> impl FnMut() -> std::time::Duration {
    let start = std::time::Instant::now();
    move || start.elapsed()
}

#[cfg(feature = "gdext-bindings")]
fn search_clock() -> impl FnMut() -> std::time::Duration {
    crate::_scaffold::bot_workers::WORKERS.clock()
}

impl ComputerFunctionThread {
    /// Linux `0x47a300`。模式字节同时传给构造器并选择新旧搜索。
    fn run(self) {
        let Self {
            sender,
            mask,
            population,
            positions,
            life,
            turn_data,
            functions,
            teams,
            turn,
            params,
            mode,
            through_obstacles,
        } = self;
        let soldier = turn.soldier_id;
        let p = params.search(mode);
        computer_function_thread(
            mode == VarMode::DiffEq,
            || {
                GraphwarFunctionEvolutionator::new(
                    mask,
                    positions,
                    life,
                    turn_data,
                    functions,
                    teams,
                    mode,
                    params.limit,
                    through_obstacles,
                )
            },
            |mut ai| {
                let mut rng = ChaCha12::from_seed(&seed_from_os());
                let mut next = || rng.next_u64();
                let initial = ai.functions.lock().unwrap().get_function(soldier);
                let (origin, flip) = ai.shooter_origin(soldier);
                GraphwarFunctionEvolutionator::calculate_functions_old(
                    initial,
                    &p,
                    mode,
                    origin,
                    flip,
                    &mut next,
                    &mut search_clock(),
                    |tokens, phase| ai.score_function(tokens, soldier, phase.step()),
                )
            },
            |mut ai| {
                let mut rng = ChaCha12::from_seed(&seed_from_os());
                let mut next = || rng.next_u64();
                let (origin, flip) = ai.shooter_origin(soldier);
                GraphwarFunctionEvolutionator::calculate_functions(
                    population,
                    &p,
                    mode,
                    origin,
                    flip,
                    &mut next,
                    &mut search_clock(),
                    |tokens, phase| ai.score_function(tokens, soldier, phase.step()),
                )
            },
            |result| sender.send(result).is_ok(),
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// `level` → 六档的**边界**逐个钉住：`0/3` 一档、`4/10` 一档、`11/25` 一档、
    /// `26/100` 一档、`101/250` 一档、`251` 起一档。
    #[test]
    fn level_bounds_map_to_six_tiers() {
        assert_eq!(tier_for_level(0), 0);
        assert_eq!(tier_for_level(3), 0);
        assert_eq!(tier_for_level(4), 1);
        assert_eq!(tier_for_level(10), 1);
        assert_eq!(tier_for_level(11), 2);
        assert_eq!(tier_for_level(25), 2);
        assert_eq!(tier_for_level(26), 3);
        assert_eq!(tier_for_level(100), 3);
        assert_eq!(tier_for_level(101), 4);
        assert_eq!(tier_for_level(250), 4);
        assert_eq!(tier_for_level(251), 5);
        assert_eq!(tier_for_level(1_000_000), 5);
        // 阈值 = docs/13-ai.md §1 的"代数"列 + 1
        for (bound, generations) in LEVEL_BOUNDS.iter().zip([3u32, 10, 25, 100, 250]) {
            assert_eq!(*bound, generations, "上界 = 代数上限");
            assert_eq!(
                tier_for_level(generations) + 1,
                tier_for_level(generations + 1)
            );
        }
    }

    /// 精英数 = `docs/13-ai.md` §1 的"种群"列 / 5，且第五条与第六条相同。
    #[test]
    fn elite_is_population_over_five() {
        let population = [50u32, 100, 150, 200, 250, 250];
        for (tier, pop) in population.iter().enumerate() {
            let level = match tier {
                0 => 0,
                1 => 4,
                2 => 11,
                3 => 26,
                4 => 101,
                _ => 251,
            };
            assert_eq!(tier_for_level(level) as usize, tier);
            assert_eq!(elite_for_level(level), pop / 5);
            assert_eq!(ELITE_PER_TIER[tier], pop / 5);
        }
        assert_eq!(PER_SLOT_INDIVIDUALS, 5, "第 4 个实参是常数 5");
    }

    /// `limit` 六档 = `docs/13-ai.md` §1 的 `limit` 列（调用点直接读到的立即数）。
    #[test]
    fn limit_matches_the_documented_column() {
        let probe = [0u32, 4, 11, 26, 101, 251];
        let documented = [5u32, 5, 10, 15, 25, 200];
        for (tier, level) in probe.iter().enumerate() {
            assert_eq!(limit_for_level(*level), documented[tier], "tier {tier}");
            assert_eq!(LIMIT_PER_TIER[tier], documented[tier]);
            assert_eq!(NewBot::from_level(1, *level).limit, documented[tier]);
        }
    }

    /// 名字池 6 项、与 `level` **无数据流**：同一个 level 换下标就换名字。
    #[test]
    fn name_is_independent_of_level() {
        assert_eq!(BOT_NAMES.len(), 10);
        assert_eq!(bot_name(0), "Deep Thought");
        assert_eq!(bot_name(5), "Deep Blue");
        assert_eq!(bot_name(9), "ChatGPT");
        assert_eq!(bot_name(10), "Deep Thought", "% 10 回绕");
        let a = BotProfile::new(0, 0);
        let b = BotProfile::new(0, 5);
        assert_eq!(a.skin, b.skin, "同一个 level ⇒ 同一个皮肤");
        assert_ne!(a.name, b.name);
        assert_eq!(a.face, BOT_FACE);
        assert_eq!(a.hat, BOT_HAT);
    }

    /// 建档会按顺序发 5 条 request；tag 的低 8 位就是判别值。
    #[test]
    fn profile_events_cover_five_requests() {
        let profile = BotProfile::new(26, 4);
        assert_eq!(profile.skin, "bot_3");
        let events = add_computer_player_events(42, &profile);
        let tags: Vec<u8> = events.iter().map(|e| e.discriminant()).collect();
        assert_eq!(tags, vec![59, 50, 52, 54, 66]);
        assert_eq!(
            events[0],
            BotEvent::NameRequest {
                player_id: 42,
                name: "Multivac"
            }
        );
        assert_eq!(events[1].tag(), 0x8000_0000_0000_0032);
    }

    #[test]
    fn turn_captures_handles_and_worker_copies_current_state() {
        use crate::graphwar_life_manager::Status;
        use crate::graphwar_remote_event_handler::assemble_remote_modules;

        let queue = Rc::default();
        let modules = assemble_remote_modules(Rc::clone(&queue));
        let mut bots = ComputerPlayers {
            container: Rc::downgrade(&modules),
            event_queue: queue,
            ..Default::default()
        };
        let life = bots.module::<LifeState>();
        let teams = bots.module::<GraphwarTeamManager>();
        bots.add_with_name_word(NewBot::from_level(7, 3), 0);
        let saved = Rc::new(RefCell::new(None));
        let out = saved.clone();
        let mut launch: Worker = Box::new(move |job| {
            out.replace(Some(job));
            None
        });
        bots.handle_turn_info_event(&QueuedEvent::TurnInfo {
            player_id: 7, soldier_id: 11,
        }, &mut launch);
        let job = saved.take().unwrap();
        assert!(Arc::ptr_eq(&job.life, &life.borrow().data));
        assert!(Arc::ptr_eq(&job.teams, &teams.borrow().data));
        life.borrow_mut().set_alive(11, false, Some(23));
        teams.borrow_mut().add_to_team(11, GraphwarTeam::Team2);
        let ai = GraphwarFunctionEvolutionator::new(
            job.mask, job.positions, job.life, job.turn_data, job.functions, job.teams,
            job.mode, job.params.limit, job.through_obstacles,
        );
        life.borrow_mut().set_alive(11, true, None);
        teams.borrow_mut().remove_from_team(11);
        let snapshot = ai.config.life.lock().unwrap();
        assert_eq!(snapshot.status(11), Some(Status::Dead));
        assert_eq!(snapshot.actual_death_tick.get(&11), Some(&23));
        assert_eq!(ai.teams.lock().unwrap().get(&11), Some(&GraphwarTeam::Team2));
    }


    #[test]
    fn state_waits_for_a_result() {
        let mut bots = ComputerPlayers::default();
        let turn = TurnInfo {
            player_id: 232,
            soldier_id: 70,
        };
        assert!(!bots.start_turn(turn, |_, _, _, _| unreachable!()));
        bots.add_computer_player(NewBot::from_level(232, 1000));
        assert_eq!(bots.get(232).unwrap().state(), BOT_STATE_READY);
        let mut result = None;
        assert!(bots.start_turn(turn, |tx, params, previous, through| {
            assert_eq!(params.limit, 200);
            assert!(previous.is_empty() && !through);
            result = Some(tx);
            None
        }));
        assert_eq!(bots.get(232).unwrap().state(), BOT_STATE_RUNNING);
        assert!(bots.handle_tick().is_empty());
        assert!(!bots.start_turn(turn, |_, _, _, _| unreachable!()));
        result
            .unwrap()
            .send(vec![Individual::new(vec![crate::Token::constant(1.)])])
            .unwrap();
        assert_eq!(bots.handle_tick(), vec![232]);
        assert_eq!(bots.get(232).unwrap().state(), BOT_STATE_READY);
        assert!(bots.handle_tick().is_empty());
    }

    #[test]
    fn mode_selects_candidate_count_and_branch() {
        let p = BotData::new(NewBot::from_level(7, 26)).params;
        assert_eq!(p.search(VarMode::Normal).population, 200);
        assert_eq!(p.search(VarMode::DiffEq).population, 40);
    }

    #[test]
    fn entity_removed_erases_the_bot() {
        let mut bots = ComputerPlayers::default();
        bots.add_computer_player(NewBot::from_level(7, 4));
        assert_eq!(bots.len(), 1);
        assert!(bots.handle_entity_removed_event(7));
        assert!(!bots.handle_entity_removed_event(7), "再删一次返回 false");
        assert!(bots.is_empty());
    }

    /// 订阅的三条事件，名字与长度对得上（长度就是 strlen）。
    #[test]
    fn subscription_names_and_lengths() {
        for (name, len) in SUBSCRIBED_EVENTS {
            assert_eq!(name.len(), len, "{name}");
        }
    }
}

/// Linux `0x47a300`，Android `0x4afef0`。构造 → 按模式选择一次搜索 → 尝试发回。
/// 返回 bool 仅供调用方检查通道，原版直接析构未送达的种群。
pub fn computer_function_thread<P, R>(
    use_old: bool,
    make: impl FnOnce() -> P,
    calc_old: impl FnOnce(P) -> R,
    calc_new: impl FnOnce(P) -> R,
    send: impl FnOnce(R) -> bool,
) -> bool {
    // ① 0x4aff50
    let evo = make();
    // ② 0x4aff58 的分支：位 0 == 0 ⇒ 新算法，否则老算法
    let result = if use_old {
        calc_old(evo)
    } else {
        calc_new(evo)
    };
    // ③ 0x4affd0
    send(result)
}
