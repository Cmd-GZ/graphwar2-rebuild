//! 玩家条目：`GraphwarPlayerManager`（`player_id → connection_id` 一张表 + 两条事件）。
//!
//! 本模块回答三件事：**"玩家 ↔ 连接"这张表长什么样**、**`PlayerInfo`(13) 的载荷**、
//! **一个连接的最后一个人被删掉时会发生什么**（→ 级联一条 `ConnectionRemoved`(6)，§4）。
//!
//! 证据分级沿用仓库约定：**逐位验证** / **观测** / **推断** / **未知**。
//! 地址一律 **vaddr**（Ghidra = vaddr + `0x100000`）。
//!
//! 〔观测〕Windows 将新分配和接收现有编号分成 `add_new_player` 与 `add_player`。
//! 六个新建或查询方法见 `tools/manager_identity.py`，下表针对 ELF。
//!
//! ## 1. 方法与收集器
//!
//! Linux 的字节数按 .eh_frame FDE 复核，Android 取符号长度。
//!
//! | 函数 | Linux vaddr / 字节 | arm64 vaddr / 字节 | 源码行 | 职责 | 等级 |
//! |---|---|---|---|---|---|
//! | `new` | `0x455410` / 345 | `0x49d170` / 396 | 36 | 注册连接与移除回调 | 观测 |
//! | `add_player` | 宿主内联 | `0x49ce1c` / 148 | 66, 74 | 写表 + 发 `PlayerInfo`(13) | 观测 |
//! | `send_all_info_events` | `0x455160` / 233 | `0x49ceb0` / 240 | 91 | 遍历整表逐条发 (13) | 观测 |
//! | `handle_entity_removed_event` | `0x455250` / 384 | `0x49cfa0` / 372 | 120, 124 | 删一条并查剩余玩家 | 观测 |
//! | `get_players_from_connection` | `0x455306 / 0x517118` 调共享收集器 | `0x49d040 / 0x40960c` 同形 | 未定 | 按连接号筛出玩家 | 观测 |
//!
//! 前四条有 Android 同名入口。第五条的两层闭包名来自四版 Mac 两种架构，
//! 见 tools/client_wait_oracle.py。Linux 的 `0x3bf230` 同时接收玩家表和士兵表，
//! 不能把整个入口独占归给本模块。实际调用点见 fixtures/owner_queries.tsv。
//!
//! 〔观测〕tools/owner_sync.py 在十份映像直接执行重发和移除回调。6 号事件的
//! 断开原因均为 None，空值的首字在两个 ELF 中是 1<<63，在 Mac 是 u64::MAX。
//!
//! ## 2. 数据形状（逐位）
//!
//! 一张表，在 `self + 0x18`，hashbrown 步长 8 ⇒ `HashMap<u32, u32>`：
//!
//! ```text
//! +0x18 ctrl        +0x20 bucket_mask
//! +0x28 growth_left +0x30 items
//! +0x38 RandomState            ← hasher 在表基 + 0x20
//! ```
//!
//! `handle_entity_removed_event` 里 `hash(self + 0x38)` + `remove_entry(self + 0x18, ..)`
//! 又一次给出 `docs/10` §14.3 那条"一张表，不是两张"的同一形状
//! （`self+0x38` 是**同一张表的 hasher**，不是第二张表）。
//!
//! ## 3. `PlayerInfo`(13) 的载荷：两个 u32（逐位）
//!
//! arm64 `add_player`（事件基址 `sp+0x8`）：
//!
//! ```text
//! stp w20, w19, [sp, #0x10]     ; +0x08 = w1（player_id）、+0x0c = w2（connection_id）
//! mov x8, #0xd ; movk x8, #0x8000, lsl #48 ; str x8, [sp,#0x8]   ; tag = 13
//! ```
//!
//! 参数顺序（`w1` = 第一个 u32，`w2` = 第二个 u32）由 `self+0x18` 表的 key 决定：
//! `insert(self + 0x18, w1, w2)` ⇒ **key = `player_id`、value = `connection_id`**。
//! `send_all_info_events` 侧把 entry 的 8 字节整块 `ldur d0, [.., #-0x8]` 拷进载荷，
//! 顺序与表的 (key, value) 一致 —— 两条独立路径给出同一个 (player_id, connection_id) 次序。
//!
//! ⇒ 载荷 = `{ player_id @+0x08, connection_id @+0x0c }`，共 **8** 字节。
//!
//! 与 `local_player_manager` 的对应关系由此闭合：那边 `handle_player_info` 读的是
//! `event+8`（`player_id`，往 `Vec` 里 push）和 `event+0xc`（`connection_id`，与自己比）。
//!
//! ## 4. `handle_entity_removed_event`：删一条 + **级联**
//!
//! ```text
//! assert tag == 14
//! let id = event.u32(+0x08)
//! let old = self.players.remove(&id)              ; 返回旧 connection_id（Option<u32>）
//! if let Some(conn) = old {
//!     let rest: Vec<u32> = self.players.iter()
//!         .filter(|(_, c)| **c == conn).map(|(p, _)| *p).collect();
//!     if rest.is_empty() {                        ; ← 关键：**该连接已经没人**
//!         emit(ConnectionRemoved { .., conn @+0x20 })
//!     }
//! }
//! ```
//!
//! 逐位依据（x86 `0x455250`）：`remove_entry` 返回的 `Option<u32>` 判别位在
//! `[rsp+0x28]`、值在 `[rsp+0x30]`，值被搬到 `ebp` 再存 `[rsp+0xc]` 供 filter 闭包用；
//! `SpecFromIterNested::from_iter` 的返回位（`Vec` 的 cap/ptr/len）在 `rsp+0x10/0x18/0x20`，
//! 紧接着 `cmpq $0x0, 0x20(%rsp)` 判 **len == 0**；随后才发事件，事件里
//! `mov %r12,0x30(%rsp)`（`+0x08` = `0x8000…`）、`mov %ebp,0x48(%rsp)`（`+0x20` = 那个 `conn`）。
//!
//! ⇒ 语义：**一个连接的最后一条玩家记录被删掉时，替它发一条 `ConnectionRemoved`(6)**。
//!
//! 〔逐位〕`tools/manager_sync_oracle.py` 在 Linux 0x3d3630 中处理实体移除，
//! 发出 6 的分支由 0x504500 序列化为带 `connection_id` 和 `reason: null` 的报文。
//! 〔观测〕+8 存 `Option<String>`，本分支写 None。+32 是被移除玩家的连接号。
//! 在 `tools/room_cycle_oracle.py` 中，玩家 70 属于连接 11，玩家 73 属于连接 12。
//! 第 4 项和第 5 项都通过共享队列订阅 5、14。二者及第 7 项的派发顺序由桶序决定。

use crate::events::Event;

/// `player_info_event` 的判别值。
pub const EVENT_PLAYER_INFO: u16 = 13;
/// `connection_removed_event` 的判别值（本模块**级联时发**）。
pub const EVENT_CONNECTION_REMOVED: u16 = 6;
/// `new_connection_event` 的判别值（订阅 1）。
pub const EVENT_NEW_CONNECTION: u16 = 5;
/// `entity_removed_event` 的判别值（订阅 2）。
pub const EVENT_ENTITY_REMOVED: u16 = 14;

/// 玩家表在 `self` 里的起始偏移。
pub const PLAYER_MAP_OFFSET: usize = 0x18;
/// 玩家表 hasher 相对表基的偏移（`hash(self + 0x38)`）。
pub const PLAYER_MAP_HASHER_OFFSET: usize = 0x20;

/// `PlayerInfo`(13) 载荷里 `player_id` 的偏移。
pub const PLAYER_INFO_PLAYER_OFFSET: usize = 0x08;
/// `PlayerInfo`(13) 载荷里 `connection_id` 的偏移。
pub const PLAYER_INFO_CONNECTION_OFFSET: usize = 0x0c;

/// `connection_removed_event`(6) 载荷里 `connection_id` 的偏移（消费者侧观测，见模块文档 §4）。
pub const CONNECTION_REMOVED_ID_OFFSET: usize = 0x20;
/// 级联发 (6) 时载荷 `+0x08` 的常量哨兵（x86 `mov %r12,0x30(%rsp)`，`r12 = 0x8000…`）。
pub const CONNECTION_REMOVED_NONE_MARKER: u64 = 0x8000_0000_0000_0000;

/// 一条订阅。
#[derive(Debug, Clone, Copy)]
pub struct Subscription {
    /// 事件名。
    pub name: &'static str,
    /// 判别值。
    pub tag: u16,
    /// 处理方法名。
    pub handler: &'static str,
}

/// `GraphwarPlayerManager::new` 的两条订阅（逐位，见模块文档 §1）。
pub const SUBSCRIPTIONS: [Subscription; 2] = [
    Subscription {
        name: "new_connection_event",
        tag: EVENT_NEW_CONNECTION,
        handler: "send_all_info_events",
    },
    Subscription {
        name: "entity_removed_event",
        tag: EVENT_ENTITY_REMOVED,
        handler: "handle_entity_removed_event",
    },
];

/// `player_info_event`(13) 的载荷（两个 u32，见模块文档 §3）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct PlayerInfo {
    /// `+0x08`：玩家 id（表 key）。
    pub player_id: u32,
    /// `+0x0c`：连接 id（表 value）。
    pub connection_id: u32,
}

impl PlayerInfo {
    /// 事件判别值。
    pub const TAG: u16 = EVENT_PLAYER_INFO;
    /// 载荷字节数（两个 u32）。
    pub const PAYLOAD_SIZE: usize = 8;
    /// 完整 tag word。
    pub const fn tag_word() -> u64 {
        0x8000_0000_0000_0000 | EVENT_PLAYER_INFO as u64
    }
}

/// 级联发出去的 `connection_removed_event`(6)。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ConnectionRemoved {
    /// `+0x20`：已经没有玩家的那个连接 id。
    pub connection_id: u32,
}

impl ConnectionRemoved {
    /// 事件判别值。
    pub const TAG: u16 = EVENT_CONNECTION_REMOVED;
    /// 载荷 `+0x08` 处的恒定哨兵（见模块文档 §4 末）。
    pub const NONE_MARKER: u64 = CONNECTION_REMOVED_NONE_MARKER;
    /// 完整 tag word。
    pub const fn tag_word() -> u64 {
        0x8000_0000_0000_0000 | EVENT_CONNECTION_REMOVED as u64
    }
}

use std::cell::RefCell;
use std::rc::{Rc, Weak};

use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::weak_caller::WeakCaller;

/// `GraphwarPlayerManager` 的可判定状态：一张 `player_id → connection_id` 表。
///
/// # 事件流（任务 40 补，`wired` 的第二件）
///
/// `new`（x86 `0x455410`）订阅 [`SUBSCRIPTIONS`] 那两条（`观测`）：
///
/// ```text
/// 0x45547c  lea rsi,'new_connection_event' / 0x45548a mov edx,0x14 / 0x455495 call subscribe
///           r8 = slot 0x9568d0 (+0x20 = 0x9568f0 → 跳板 0x4553d0 → 0x455160 send_all_info_events)
/// 0x4554cd  lea rsi,'entity_removed_event' / 0x4554db mov edx,0x14 / 0x4554e6 call subscribe
///           r8 = slot 0x9568f8 (+0x20 = 0x956918 → 跳板 0x4553f0 → 0x455250 handle_entity_removed_event)
/// ```
///
/// 发方向两条，与本模块文档 §3/§4 的 `逐位` 结论一致：`PlayerInfo`(13)（`add_player` 与
/// `send_all_info_events`）、`ConnectionRemoved`(6)（`handle_entity_removed_event` 的级联）。
#[repr(C)]
#[derive(Debug, Clone, Default)]
pub struct GraphwarPlayerManager {
    self_weak: Weak<RefCell<Self>>,
    event_queue: Rc<RefCell<GraphwarEventQueue>>,
    container: Weak<RefCell<GraphwarModuleContainer>>,
    pub players: std::collections::HashMap<u32, u32>,
}

const _: () = {
    assert!(std::mem::size_of::<GraphwarPlayerManager>() == 72);
    assert!(std::mem::offset_of!(GraphwarPlayerManager, players) == 0x18);
};

impl GraphwarPlayerManager {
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
                players: Default::default(),
            })
        });
        manager.borrow_mut().subscribe_to_events_event_handler(handler);
        manager
    }

    fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler) {
        let replay = self.self_weak.clone();
        handler.subscribe_to_event(SUBSCRIPTIONS[0].name, Box::new(move |_| {
            WeakCaller::call_0(replay.clone(), Self::send_all_info_events);
        }));
        let removed = self.self_weak.clone();
        handler.subscribe_to_event(SUBSCRIPTIONS[1].name, Box::new(move |event| {
            WeakCaller::call(removed.clone(), Self::handle_entity_removed_event, event);
        }));
    }

    /// Windows 0x11c790。先取共享 ID，再走与显式编号相同的插表、入队路径。
    pub fn add_new_player(&mut self, connection_id: u32) -> u32 {
        let player_id = crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id();
        self.add_player(player_id, connection_id);
        player_id
    }

    /// `add_player(player_id, connection_id)`：写表 + 发一条 (13)。
    pub fn add_player(&mut self, player_id: u32, connection_id: u32) {
        self.players.insert(player_id, connection_id);
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
                player_id,
                connection_id,
            }));
    }

    /// 0x455160。按表的迭代顺序逐个入队。
    pub fn send_all_info_events(&mut self) {
        for (&player_id, &connection_id) in &self.players {
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
                    player_id,
                    connection_id,
                }));
        }
    }

    /// 0x455250。删除后只有该连接已无人时才入队 6。标签不符在 0x455389 panic。
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) = event else {
            panic!()
        };
        let Some(connection_id) = self.players.remove(entity_id) else {
            return;
        };
        // 0x455306 收集该连接剩余玩家，0x45530b 检查 Vec 的长度。
        if self.get_players_from_connection(connection_id).is_empty() {
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::ConnectionRemoved(
                    ge::ConnectionRemovedEvent {
                        connection_id,
                        reason: None,
                    },
                ));
        }
    }

    /// 取走发件箱。
    pub fn take_outbox(&mut self) -> Vec<Event> {
        self.local_outbox().drain_tags()
    }

    pub(crate) fn local_outbox(&self) -> std::cell::RefMut<'_, GraphwarEventQueue> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue.borrow_mut()
    }

    /// 发件箱里有几条。
    pub fn outbox_len(&self) -> usize {
        self.event_queue.borrow().len()
    }

    /// Windows 0x11c820 返回原表迭代器状态。Mac 的回合初始化与
    /// remove_all_players 收集器使用 `Keys<u32, u32>`，见 tools/turn_initialization_oracle.py。
    pub fn get_all_players(&self) -> std::collections::hash_map::Keys<'_, u32, u32> {
        self.players.keys()
    }

    /// Windows 0x11c860。高 32 位非零时走转换失败分支。
    pub fn get_num_players(&self) -> u32 {
        self.players.len().try_into().unwrap()
    }

    /// Windows 0x11cf30。玩家 ID 与连接 ID 可能不同。
    pub fn is_player(&self, entity_id: u32) -> bool {
        self.players.contains_key(&entity_id)
    }

    /// Windows 0x11c9a0 和 Linux 0x3e59dd。按无符号连接 ID 取最小值。
    pub fn get_leader_connection_id(&self) -> Option<u32> {
        self.players.values().copied().min()
    }

    /// Windows 0x11c560。返回玩家所属的连接 ID。
    pub fn get_player_connection_id(&self, player_id: u32) -> Option<u32> {
        self.players.get(&player_id).copied()
    }

    /// Mac 2.0.60 的 0xe37b0 / 0xa2958 保留此方法的 filter 和 map 闭包名。
    /// Linux 0x517118 与士兵查询共用 0x3bf230，按桶序收集属于该连接的所有玩家。
    pub fn get_players_from_connection(&self, connection_id: u32) -> Vec<u32> {
        self.players
            .iter()
            .filter(|(_, c)| **c == connection_id)
            .map(|(p, _)| *p)
            .collect()
    }

    /// 表里有多少人。
    pub fn len(&self) -> usize {
        self.players.len()
    }

    /// 表是否为空。
    pub fn is_empty(&self) -> bool {
        self.players.is_empty()
    }
}

#[cfg(test)]
mod inline_tests {
    use super::*;

    #[test]
    fn player_info_is_two_u32() {
        assert_eq!(PlayerInfo::PAYLOAD_SIZE, 8);
        assert_eq!(
            (PLAYER_INFO_PLAYER_OFFSET, PLAYER_INFO_CONNECTION_OFFSET),
            (0x08, 0x0c)
        );
        assert_eq!(PlayerInfo::tag_word(), 0x8000_0000_0000_000d);
        assert_eq!(ConnectionRemoved::tag_word(), 0x8000_0000_0000_0006);
        assert_eq!(CONNECTION_REMOVED_ID_OFFSET, 0x20);
    }

    #[test]
    fn cascade_only_on_last_player_of_connection() {
        let mut m = GraphwarPlayerManager::default();
        m.add_player(1, 100);
        m.add_player(2, 100);
        m.add_player(3, 200);
        let mut players = m.get_players_from_connection(100);
        players.sort_unstable();
        assert_eq!(players, [1, 2]);
        m.take_outbox();
        // 同连接还有一个人 ⇒ 不级联。
        m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 1,
        }));
        assert_eq!(m.outbox_len(), 0);
        // 最后一个 ⇒ 级联一条 (6)。
        m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 2,
        }));
        assert_eq!(m.outbox_len(), 1);
        assert_eq!(
            m.event_queue.borrow_mut().get_event(),
            Some(GraphwarEvent::ConnectionRemoved(
                ge::ConnectionRemovedEvent {
                    connection_id: 100,
                    reason: None,
                }
            ))
        );
        // 不存在的 id ⇒ 什么也不发。
        m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 9,
        }));
        assert_eq!(m.outbox_len(), 0);
    }

    // ---- 任务 40：事件流（订阅方向 + 发方向）----

    #[test]
    fn new_registers_the_two_observed_subscriptions() {
        let q = Rc::new(RefCell::new(GraphwarEventQueue::default()));
        let mut h = GraphwarEventHandler::new(q.clone());
        let m = GraphwarPlayerManager::new(&mut h, q.clone(), Weak::new());
        for sub in SUBSCRIPTIONS {
            assert_eq!(h.subscriber_count(sub.name), 1);
        }
        assert_eq!(m.borrow().outbox_len(), 0);
        m.borrow_mut().add_player(91, 400);
        q.borrow_mut()
            .add_event(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 91 }));
        assert_eq!(
            q.borrow_mut().get_event(),
            Some(GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
                player_id: 91,
                connection_id: 400
            }))
        );
        h.process_next_event().unwrap();
        assert_eq!(
            q.borrow_mut().get_event(),
            Some(GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
                connection_id: 400,
                reason: None
            }))
        );
        drop(m);
        q.borrow_mut()
            .add_event(GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 15 }));
        h.process_events();
        assert!(q.borrow().is_empty());
    }

    /// 发方向：写表 → `PlayerInfo`(13)；级联 → `ConnectionRemoved`(6)。
    #[test]
    fn outbox_tracks_the_two_emitters() {
        let mut m = GraphwarPlayerManager::default();
        m.add_player(1, 100);
        let events = m.take_outbox();
        assert_eq!(events, vec![Event::PlayerInfo]);
        assert_eq!(events[0].wire_tag(), EVENT_PLAYER_INFO);
        // 同连接还有一个人 ⇒ 删掉一个**不**级联 ⇒ 不发件箱
        m.add_player(2, 100);
        let _ = m.take_outbox();
        m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 1,
        }));
        assert_eq!(m.outbox_len(), 0, "不级联就一条都不发");
        // 最后一个 ⇒ 发一条 (6)
        m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 2,
        }));
        assert_eq!(m.outbox_len(), 1);
        let events = m.take_outbox();
        assert_eq!(events, vec![Event::ConnectionRemoved]);
        assert_eq!(events[0].wire_tag(), EVENT_CONNECTION_REMOVED);
        // 不存在的 id ⇒ 不发
        m.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 9,
        }));
        assert_eq!(m.outbox_len(), 0);
    }

    /// `new_connection_event` 的处理 = 整表重播（跳板 `0x4553d0` → `0x455160`）。
    #[test]
    fn new_connection_replays_the_whole_table() {
        let mut m = GraphwarPlayerManager::default();
        m.add_player(1, 100);
        m.add_player(2, 100);
        let _ = m.take_outbox();
        m.send_all_info_events();
        assert_eq!(m.outbox_len(), 2);
        let events = m.event_queue.borrow_mut().drain_entries();
        for player_id in 1..=2 {
            assert!(
                events.contains(&GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
                    player_id,
                    connection_id: 100
                }))
            );
        }
        assert_eq!(m.get_player_connection_id(1), Some(100), "重播不改表");
    }
}
