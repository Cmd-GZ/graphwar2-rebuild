//! 队伍归属：`GraphwarTeam`（两队）、`player_id → team` 一张表、三条广播事件，
//! 外加"新玩家进哪一队"的判定。
//!
//! 本模块回答三件事：**队伍是怎么分的**、**换队/离队怎么落地**、**这跟 `docs/10` 的
//! 两张 6 色队色表是什么关系**。颜色**不在这里**（见 [`crate`] 之外的
//! `graphwar_color_manager`，`docs/10-campaign.md` §6）——`team_manager` 只维护
//! `entity_id → GraphwarTeam` 这一层。
//!
//! 证据分级沿用仓库约定：**逐位验证** / **观测**（能指到地址或字节）/ **推断** / **未知**。
//! 地址一律写 **vaddr**（Ghidra = vaddr + `0x100000`）；arm64 侧地址来自未 strip 的
//! 2.0.60 `libgraphwarrust.so` 的 `.symtab`，用来做**跨架构对名**。
//!
//! ## 1. 函数清单（全部已定位）
//!
//! | 函数 | x86 vaddr | arm64 vaddr / 长度 | 职责 | 等级 |
//! |---|---|---|---|---|
//! | `add_to_team` | `0x3c17d0` | `0x498f8c` / 456 B | 上锁、写表、广播 `TeamInfo` | 观测 |
//! | `remove_from_team` | `0x3c1980` | `0x499154` / 488 B | 上锁、删表、**删到了才**广播 `RemoveTeam` | 观测 |
//! | `（分队判定）` | `0x3c1b40` | **arm64 里被内联，无符号** | 数两队人数，返回新玩家该进哪队 | 观测 |
//! | `send_all_info_events` | `0x3c1cf0` | `0x49933c` / 564 B | 遍历整表逐条广播 `TeamInfo` | 观测 |
//! | `handle_entity_removed_event` | `0x3c1f40` | `0x499570` / 60 B | 断言 tag=14，转 `remove_from_team` | 观测 |
//! | `new` | `0x3c1fc0` | `0x49960c` / 396 B | 订阅 `new_connection_event` / `entity_removed_event` | 观测 |
//! | `get_team` | `0x3c2120` | `0x499798` / 520 B | 查表，**查不到返回 2** | 观测 |
//! | `GraphwarTeam` serde | `0x3cbe80` 写出 | `0x4999a0` / 724 B | serde 变体名 `Team1` / `Team2` | 观测 |
//!
//! `add_to_team` / `remove_from_team` 两个都有"唯一 `panic::Location` 锚"
//! （`fixtures/name_to_addr.tsv`：`src/graphwar_team_manager.rs:89:41` /
//! `:96:41`），`get_team` 在 `:103:26`。**四对**双向唯一锚落在同一个文件，
//! 所以这张表的地址与名字都不是猜的。
//!
//! ## 2. 数据结构：`Mutex<HashMap<u32, GraphwarTeam>>`（观测）
//!
//! 反编译里所有入口的第一段都是同一套：
//!
//! ```text
//! data  = self[0x18]
//! lock  = data[0x10]                 ; std::sync::Mutex 的锁字
//! poison= data[0x14]                 ; poison 字节；置位时走 unwrap 失败
//! map   = HashMap { ctrl: data[0x18], bucket_mask: data[0x20],
//!                   growth_left: data[0x28], items: data[0x30],
//!                   RandomState: data[0x38] }        ; 值按 hashbrown 布局
//! ```
//!
//! 键值对的**桶步长是 8 字节**：键 `u32` 在桶首、值 `u8` 在桶 `+4`
//! （`get_team` 里 `-8 - 8i` 取键、`-4 - 8i` 取值，`0x3c2190` 一带）。
//! ⇒ `HashMap<u32, GraphwarTeam>` 而 `GraphwarTeam` **占 1 字节**。
//!
//! 表用 `RandomState` 做哈希 ⇒ **遍历顺序每进程随机**。这解释了为什么
//! `send_all_info_events` 发出的 `TeamInfo` 顺序不可复现（与 `docs/10` §5.4
//! "颜色不可由种子复现"同源），也提醒任何"按遍历序复刻"的写法都是错的。
//!
//! ## 3. `GraphwarTeam` 字节与名称
//!
//! Linux `0x3cbe80` 序列化字段。`0x3cbee1..0x3cbef3` 按值最低位选择
//! `0x1be2c0` 或 `0x1be2c5`，长度均为 5。原版写出 `0 → Team1`、
//! `1 → Team2` 的字段字节见 `tools/life_team_oracle.py`（逐位）。
//!
//! `get_team` 查不到时返回 **2**——那是 `Option<GraphwarTeam>` 的 niche 编码
//! （`None = 2`），**不是**第三个队。所以对外接口返回 `Option`，不返回哨兵。
//!
//! ## 4. 新玩家进哪一队：**人数少的那队，平手进 Team1**（观测）
//!
//! `0x3c1b40` 遍历整表累加**两个量**，最后返回一个 `bool`：
//!
//! ```text
//! sum     = Σ (team as i32)          // 即 #Team2
//! flipped = Σ ((team as i32) ^ 1)    // 即 #Team1
//! return sum < flipped
//! ```
//!
//! Linux `0x3c1c1c` 以 `cmp eax,r8d / setg al` 比较两个 32 位有符号累加值。
//! 两个计数器都按 32 位回绕。`tools/life_team_oracle.py` 覆盖平局与两种人数差。
//!
//! 两个变量在 `team ∈ {0,1}` 上分别等于 `#Team2` 与 `#Team1`，于是
//! **返回值 1（= Team2）当且仅当 `#Team2 < #Team1`**。空表时 `0 < 0` 为假 ⇒
//! 第一个进房的人一定进 **Team1**（与 `docs/10` §6"Team1 是暖色/左侧"一致，
//! 也与"打靶关只有人类、人类队是 Team1"一致）。
//!
//! Linux `GraphwarGameStateManager::request_new_player` 在 `0x4739ce` 检查
//! Setup，在 `0x473a34` 检查 10 个玩家的上限，`0x473a54` 从 `0x9c10c0`
//! 取实体号。`0x473ae0` 调分队函数，`0x473b0c` 写玩家的队伍。
//! 分队计数遍历的是整张实体表。只有表中仅有玩家且无人换队、离开时，
//! 连续进房才保证交替。`0x473ee8 / 0x474002` 换队时分别写玩家及其士兵。
//!
//! ## 5. 事件（观测）
//!
//! 事件枚举的判别值（低 8 位）与 `src/events.rs` 的表逐条吻合：
//!
//! | 事件 | 判别值 | tag 字面量 | 载荷 |
//! |---|---|---|---|
//! | `team_info_event` | 24 | `0x8000_0000_0000_0018` | `{ player_id: u32, team: u8 }` |
//! | `remove_team_event` | 25 | `0x8000_0000_0000_0019` | `{ player_id: u32 }` |
//! | `entity_removed_event` | 14 | `0x8000_0000_0000_000e` | `{ entity_id: u32 }` |
//!
//! 队伍写入与删除均在持锁期间发事件，删除不存在的 ID 不发 25。
//! 新连接只重发 24。虚表入口和两个处理器可用 `tools/life_team_oracle.py`
//! 复核。分队函数名沿用跨构建指认，Android 没有同名独立符号。

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::{Rc, Weak};
use std::sync::{Arc, Mutex};

use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::{GraphwarEventQueue, QueuedEvent};
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::weak_caller::WeakCaller;

/// `GraphwarTeam` 的两支。
///
/// 原版 `0x3cbe80` 写出 0 → Team1、1 → Team2。见模块文档 §3。
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, serde::Serialize, serde::Deserialize)]
#[repr(u8)]
pub enum GraphwarTeam {
    Team1 = 0,
    Team2 = 1,
}

/// `get_team` 查不到时二进制返回的字面量（`Option` 的 `None` niche）。
///
/// 它**不是**第三个队——把 2 当队伍用会把"没分队"的人算进某一队。
pub const MISSING_TEAM_BYTE: u8 = 2;

impl GraphwarTeam {
    pub const fn wire_name(self) -> &'static str {
        match self {
            GraphwarTeam::Team1 => "Team1",
            GraphwarTeam::Team2 => "Team2",
        }
    }

    /// 从表里存的字节还原；只认 0 / 1，其余一律 `None`。
    pub const fn from_byte(byte: u8) -> Option<Self> {
        match byte {
            0 => Some(GraphwarTeam::Team1),
            1 => Some(GraphwarTeam::Team2),
            _ => None,
        }
    }

    /// 写回表里的字节。
    pub const fn as_byte(self) -> u8 {
        self as u8
    }

    /// 取反（换队）。`docs/10` §3.6 说换队伴随 `flip` 取反，两者都源于这个 0/1 键。
    pub const fn other(self) -> Self {
        match self {
            GraphwarTeam::Team1 => GraphwarTeam::Team2,
            GraphwarTeam::Team2 => GraphwarTeam::Team1,
        }
    }
}

/// 事件判别值（低 8 位）——与 `src/events.rs` 的表逐条吻合。
pub const EVENT_ENTITY_REMOVED: u8 = 14;
/// `team_info_event`
pub const EVENT_TEAM_INFO: u8 = 24;
/// `remove_team_event`
pub const EVENT_REMOVE_TEAM: u8 = 25;

/// 线上事件枚举的 tag 字面量：判别值 | 最高位。
///
/// 最高位是枚举布局的结果（带载荷的变体都这么编码），**判别值看低 8 位**。
pub const TAG_TEAM_INFO: u64 = 0x8000_0000_0000_0018;
/// `remove_team_event` 的 tag 字面量。
pub const TAG_REMOVE_TEAM: u64 = 0x8000_0000_0000_0019;
/// `entity_removed_event` 的 tag 字面量（`handle_entity_removed_event` 断言它）。
pub const TAG_ENTITY_REMOVED: u64 = 0x8000_0000_0000_000e;

/// `GraphwarTeamManager::new` 订阅的两条事件（名字, 名字字节数）。
///
/// 长度就是 `strlen`；反编译里是 `0x14`（= 20）两次。
pub const SUBSCRIBED_EVENTS: [(&str, usize); 2] =
    [("new_connection_event", 20), ("entity_removed_event", 20)];

/// 一条要广播出去的队伍事件。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TeamEvent {
    /// `team_info_event`：`{ player_id, team }`。
    TeamInfo { player_id: u32, team: GraphwarTeam },
    /// `remove_team_event`：`{ player_id }`。
    RemoveTeam { player_id: u32 },
}

impl TeamEvent {
    /// 线上 tag 字面量。
    pub const fn tag(&self) -> u64 {
        match self {
            TeamEvent::TeamInfo { .. } => TAG_TEAM_INFO,
            TeamEvent::RemoveTeam { .. } => TAG_REMOVE_TEAM,
        }
    }

    /// 判别值（tag 的低 8 位）。
    pub const fn discriminant_low(&self) -> u8 {
        match self {
            TeamEvent::TeamInfo { .. } => EVENT_TEAM_INFO,
            TeamEvent::RemoveTeam { .. } => EVENT_REMOVE_TEAM,
        }
    }

    /// 载荷字节数（不含 tag）：`TeamInfo` = 4+1，`RemoveTeam` = 4。
    pub const fn payload_len(&self) -> usize {
        match self {
            TeamEvent::TeamInfo { .. } => 5,
            TeamEvent::RemoveTeam { .. } => 4,
        }
    }
}

/// Linux `0x3c1fc0`。事件线程持有 32 B 管理器，计算线程共享 +24 的表。
///
/// # 事件流（任务 40 补，`wired` 的第二件）
///
/// `new`（x86 `0x3c1fc0`）**订阅 2 条**，两个 `call [slot 0x9bac88] -> 0x3d38f0`
/// （= `GraphwarEventHandler::subscribe_to_event`）：
///
/// ```text
/// 0x3c202c  lea rsi,'new_connection_event'  / 0x3c203a mov edx,0x14 / 0x3c2045 call subscribe
///           r8 = slot 0x9528c0 (+0x20 = 0x9528e0 → 跳板 0x3c1fa0 → 0x3c1cf0 send_all_info_events)
/// 0x3c207d  lea rsi,'entity_removed_event'  / 0x3c208b mov edx,0x14 / 0x3c2096 call subscribe
///           r8 = slot 0x9528e8 (+0x20 = 0x952908 → 跳板 0x3c1f80 → 0x3c1f40 handle_entity_removed_event)
/// ```
///
/// （`观测`。跳板由 `addr_probe.py callers 0x3c1cf0` / `0x3c1f40` 给出：
/// `0x3c1fb2` 与 `0x3c1f92` 各一条 `lea rsi` 指向那两个函数。）
///
#[repr(C)]
#[derive(Debug, Default)]
pub struct GraphwarTeamManager {
    pub self_weak: Weak<RefCell<Self>>,
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    pub container: Weak<RefCell<GraphwarModuleContainer>>,
    pub data: Arc<Mutex<HashMap<u32, GraphwarTeam>>>,
}

const _: () = {
    assert!(std::mem::size_of::<GraphwarTeamManager>() == 32);
    assert!(std::mem::offset_of!(GraphwarTeamManager, container) == 0x10);
    assert!(std::mem::offset_of!(GraphwarTeamManager, data) == 0x18);
};

pub type TeamTable = GraphwarTeamManager;

impl GraphwarTeamManager {
    pub fn new(
        handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
        container: Weak<RefCell<GraphwarModuleContainer>>,
    ) -> Rc<RefCell<Self>> {
        let manager = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                self_weak: weak.clone(),
                event_queue,
                container,
                data: Arc::default(),
            })
        });
        manager.borrow_mut().subscribe_to_events_event_handler(handler);
        manager
    }

    fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler) {
        let replay = WeakCaller::new(self.self_weak.clone());
        assert!(
            handler.subscribe_to_payload(SUBSCRIBED_EVENTS[0].0, move |event| {
                // 0x3c1fa0 仍转交事件，0x3c1cf0 重播整张表。
                replay.clone().call(
                    |manager, _| {
                        manager.send_all_info_events();
                    },
                    event,
                );
            })
        );
        let removed = WeakCaller::new(self.self_weak.clone());
        assert!(
            handler.subscribe_to_payload(SUBSCRIBED_EVENTS[1].0, move |event| {
                removed
                    .clone()
                    .call(Self::handle_entity_removed_event, event);
            })
        );
    }

    fn emit_team(&self, entity_id: u32, team: GraphwarTeam) {
        self.event_queue
            .borrow_mut()
            .add_event(QueuedEvent::TeamInfo {
                entity_id,
                team,
            });
    }

    /// 仅供探针的私有队列，不能在接入事件泵后抽走其他管理器的事件。
    pub fn take_outbox(&mut self) -> Vec<u16> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue
            .borrow_mut()
            .drain_tags()
            .into_iter()
            .map(|e| e.wire_tag())
            .collect()
    }

    /// `add_to_team`（`0x3c17d0`）：写表并广播 `TeamInfo`。
    ///
    /// 反编译顺序是**先 insert 后广播**（`FUN_0053f9b0` 写完才 `FUN_004d3530`），
    /// 所以广播时表里已经有这条了。同名玩家重复调用是**覆盖**（`HashMap::insert`）。
    pub fn add_to_team(&mut self, player_id: u32, team: GraphwarTeam) -> Vec<TeamEvent> {
        let mut data = self.data.lock().unwrap();
        data.insert(player_id, team);
        self.emit_team(player_id, team);
        vec![TeamEvent::TeamInfo { player_id, team }]
    }

    /// `remove_from_team`（`0x3c1980`）：删表，**只有真删掉了才广播** `RemoveTeam`。
    ///
    /// 这一条是逐位观测：反编译里 `HashMap::remove` 的返回值与 `2` 比较
    /// （`cmp %dl,0x2` / `je`，`0x3c1a08`），`None` 那支直接跳到解锁返回。
    pub fn remove_from_team(&mut self, player_id: u32) -> Vec<TeamEvent> {
        match self.data.lock().unwrap().remove(&player_id) {
            Some(_) => {
                self.event_queue
                    .borrow_mut()
                    .add_event(QueuedEvent::RemoveTeam {
                        entity_id: player_id,
                    });
                vec![TeamEvent::RemoveTeam { player_id }]
            }
            None => Vec::new(),
        }
    }

    /// `get_team`（`0x3c2120`）：查表；查不到是 `None`（二进制里返回 `2`）。
    pub fn get_team(&self, player_id: u32) -> Option<GraphwarTeam> {
        self.data.lock().unwrap().get(&player_id).copied()
    }

    /// `send_all_info_events`（`0x3c1cf0`）：整表重发，**不重新分配**。
    ///
    /// ⚠️ 顺序来自 `RandomState` 哈希 ⇒ **每进程不同**，不要按序断言。
    pub fn send_all_info_events(&self) -> Vec<TeamEvent> {
        self.data
            .lock()
            .unwrap()
            .iter()
            .map(|(&player_id, &team)| {
                self.emit_team(player_id, team);
                TeamEvent::TeamInfo { player_id, team }
            })
            .collect()
    }

    /// Linux `0x3c1f40` 要求 tag 14，再调用 `0x3c1980`。
    pub fn handle_entity_removed_event(&mut self, event: &QueuedEvent) {
        let QueuedEvent::EntityRemoved { entity_id } = event else {
            panic!()
        };
        self.remove_from_team(*entity_id);
    }

    /// 分队判定（`0x3c1b40`）：**照抄二进制的两条累加**，不抄结论。
    ///
    /// ```text
    /// sum     = Σ (team as i32)
    /// flipped = Σ ((team as i32) ^ 1)
    /// return if sum < flipped { Team2 } else { Team1 }
    /// ```
    ///
    /// 在 `team ∈ {0,1}` 上 `sum = #Team2`、`flipped = #Team1`，于是
    /// **Team2 条目严格少于 Team1 时才进 Team2，否则进 Team1**（平手 → Team1）。
    pub fn get_most_empty_team(&self) -> GraphwarTeam {
        Self::pick_team_from(self.data.lock().unwrap().values().map(|t| t.as_byte()))
    }

    /// [`Self::get_most_empty_team`] 的内核，直接吃字节流（便于逐值测试）。
    pub fn pick_team_from<I: IntoIterator<Item = u8>>(bytes: I) -> GraphwarTeam {
        let mut sum: i32 = 0;
        let mut flipped: i32 = 0;
        for byte in bytes {
            let v = i32::from(byte);
            sum = sum.wrapping_add(v);
            flipped = flipped.wrapping_add(v ^ 1);
        }
        if sum < flipped {
            GraphwarTeam::Team2
        } else {
            GraphwarTeam::Team1
        }
    }

    /// 两队实体数 `(Team1, Team2)`——攻略用的读数，二进制里没有这个函数。
    pub fn counts(&self) -> (u32, u32) {
        let mut c = (0u32, 0u32);
        for team in self.data.lock().unwrap().values() {
            match team {
                GraphwarTeam::Team1 => c.0 += 1,
                GraphwarTeam::Team2 => c.1 += 1,
            }
        }
        c
    }

    /// 表长（= 已在队伍里的玩家数）。
    pub fn len(&self) -> usize {
        self.data.lock().unwrap().len()
    }

    /// 表是否为空。
    pub fn is_empty(&self) -> bool {
        self.data.lock().unwrap().is_empty()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 分队算术 = "#Team2 < #Team1"，平手进 Team1。
    ///
    /// 这条把「两条累加的表达式」与「人数比较的结论」钉在一起：任何一边改了，
    /// 这个穷举会立刻红。
    #[test]
    fn pick_team_is_fewer_players_with_tie_to_team1() {
        for c1 in 0u8..12 {
            for c2 in 0u8..12 {
                let mut bytes = Vec::new();
                bytes.extend(std::iter::repeat(0u8).take(c1 as usize));
                bytes.extend(std::iter::repeat(1u8).take(c2 as usize));
                let got = GraphwarTeamManager::pick_team_from(bytes);
                let want = if c2 < c1 {
                    GraphwarTeam::Team2
                } else {
                    GraphwarTeam::Team1
                };
                assert_eq!(got, want, "c1(Team1)={c1} c2(Team2)={c2}");
            }
        }
    }

    /// 空表 ⇒ Team1；第一个人一定进 Team1。
    #[test]
    fn first_player_joins_team1() {
        let table = GraphwarTeamManager::default();
        assert_eq!(table.get_most_empty_team(), GraphwarTeam::Team1);
        assert_eq!(table.counts(), (0, 0));
    }

    /// 写表 → 广播；删表 → **只有删到了才**广播。
    #[test]
    fn add_and_remove_broadcast_shapes() {
        let mut table = GraphwarTeamManager::default();
        assert_eq!(
            table.add_to_team(7, GraphwarTeam::Team1),
            vec![TeamEvent::TeamInfo {
                player_id: 7,
                team: GraphwarTeam::Team1
            }]
        );
        assert_eq!(table.get_team(7), Some(GraphwarTeam::Team1));
        assert_eq!(
            table.remove_from_team(7),
            vec![TeamEvent::RemoveTeam { player_id: 7 }]
        );
        assert_eq!(table.get_team(7), None);
        // 再删一次：二进制里 remove 返回 None，什么都不发（`0x3c1a08` 的 `cmp dl,2`）
        assert!(table.remove_from_team(7).is_empty());
    }

    /// `entity_removed_event` 就是 `remove_from_team`；查不到时返回 `None` 而非 2。
    #[test]
    fn entity_removed_drops_the_team_row() {
        let mut table = GraphwarTeamManager::default();
        table.add_to_team(3, GraphwarTeam::Team2);
        assert_eq!(
            table.remove_from_team(3),
            vec![TeamEvent::RemoveTeam { player_id: 3 }]
        );
        assert!(table.remove_from_team(3).is_empty());
        assert_eq!(
            MISSING_TEAM_BYTE, 2,
            "二进制查不到时返回 2（niche），不是第三个队"
        );
        assert_eq!(GraphwarTeam::from_byte(MISSING_TEAM_BYTE), None);
        assert_eq!(GraphwarTeam::from_byte(0), Some(GraphwarTeam::Team1));
        assert_eq!(GraphwarTeam::from_byte(1), Some(GraphwarTeam::Team2));
    }

    /// 一直进人时两队**严格交替**：平手进 Team1，之后永远补人少的那队。
    ///
    /// 这条同时钉住"平手进 Team1"与"少的那队先补"——攻略上就是"第 1、3、5、7 个
    /// 进房的人落在 Team1"。
    #[test]
    fn roster_fills_alternately() {
        let mut table = GraphwarTeamManager::default();
        let mut names = Vec::new();
        for player in 0..8u32 {
            let team = table.get_most_empty_team();
            names.push(if team == GraphwarTeam::Team1 { 1 } else { 2 });
            table.add_to_team(player, team);
        }
        assert_eq!(names, vec![1, 2, 1, 2, 1, 2, 1, 2]);
        assert_eq!(table.counts(), (4, 4));
        assert_eq!(table.len(), 8);
        assert!(!table.is_empty());
    }

    /// 整表重发的条数 = 表长；tag 与载荷长度钉死。
    #[test]
    fn send_all_info_replays_the_whole_table() {
        let mut table = GraphwarTeamManager::default();
        table.add_to_team(1, GraphwarTeam::Team1);
        table.add_to_team(2, GraphwarTeam::Team2);
        let events = table.send_all_info_events();
        assert_eq!(events.len(), 2);
        assert!(events.iter().all(|e| e.tag() == TAG_TEAM_INFO));
        assert_eq!(TeamEvent::RemoveTeam { player_id: 0 }.payload_len(), 4);
        assert_eq!(TAG_TEAM_INFO & 0xff, EVENT_TEAM_INFO as u64);
        assert_eq!(TAG_REMOVE_TEAM & 0xff, EVENT_REMOVE_TEAM as u64);
        assert_eq!(TAG_ENTITY_REMOVED & 0xff, EVENT_ENTITY_REMOVED as u64);
    }

    /// `new` 订阅的两条事件，名字与长度都要对得上（长度就是 strlen）。
    #[test]
    fn subscription_names_and_lengths() {
        for (name, len) in SUBSCRIBED_EVENTS {
            assert_eq!(name.len(), len, "{name}");
        }
    }

    // ---- 任务 40：事件流（订阅方向 + 发方向）----

    #[test]
    fn new_registers_the_two_observed_subscriptions() {
        let queue = Rc::default();
        let mut handler = GraphwarEventHandler::with_queue(Rc::clone(&queue));
        let table = GraphwarTeamManager::new(&mut handler, queue, Weak::new());
        for (name, _) in SUBSCRIBED_EVENTS {
            assert_eq!(handler.subscriber_count(name), 1);
        }
        assert!(table.borrow().event_queue.borrow().is_empty());
    }

    #[test]
    fn outbox_tracks_the_two_emitters() {
        let mut table = GraphwarTeamManager::default();
        table.add_to_team(7, GraphwarTeam::Team1);
        assert_eq!(table.remove_from_team(7).len(), 1);
        assert!(table.remove_from_team(7).is_empty());
        assert_eq!(table.take_outbox(), [24, 25]);
        assert!(table.event_queue.borrow().is_empty());
    }

    /// `new_connection_event` 的处理 = 整表重播（跳板 `0x3c1fa0` → `0x3c1cf0`）。
    #[test]
    fn new_connection_replays_the_whole_table() {
        let mut table = GraphwarTeamManager::default();
        table.add_to_team(1, GraphwarTeam::Team1);
        table.add_to_team(2, GraphwarTeam::Team2);
        let _ = table.take_outbox();
        let replayed = table.send_all_info_events();
        assert_eq!(replayed.len(), 2, "两个人 ⇒ 重播两条");
        assert!(replayed
            .iter()
            .all(|e| e.discriminant_low() == EVENT_TEAM_INFO));
        assert_eq!(table.event_queue.borrow().len(), 2, "重播也要进发件箱");
        // 重播不改表
        assert_eq!(table.get_team(1), Some(GraphwarTeam::Team1));
        assert_eq!(table.counts(), (1, 1));
    }
}
