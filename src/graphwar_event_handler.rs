//! `graphwar_event_handler.rs`：**事件名 → 判别值**的分派层（原版 `GraphwarEventHandler`）。
//!
//! 证据分级沿用仓库约定：**逐位验证** / **观测** / **推断** / **未知**。
//! 地址一律写 **ELF vaddr**（Ghidra/REA 的反编译地址 = 本地址 + `0x100000`）。
//!
//! # 1. 为什么这个文件存在（边界证据）
//!
//! 本模块此前**没有同名文件**，内容混在 `src/events.rs`（`enum Event` + 本文件那张表 + `GameInfo`）。
//! T24 的逐函数边界审计（[`docs/06-verification.md`](../../docs/06-verification.md) (6-74)、
//! `fixtures/boundary_audit.tsv`）按 `panic::Location` 硬归属，判出两条 `mismatch`：
//!
//! | 地址 | 符号名（`fixtures/name_to_addr_v2.tsv` 三向匹配的真名） | `panic::Location` 主文件 | 锚点（原版行号） |
//! |---|---|---|---|
//! | `0x3d3630` | `GraphwarEventHandler::process_events` | `src/graphwar_event_handler.rs` | 1（`:467`） |
//! | `0x3d38f0` | `GraphwarEventHandler::subscribe_to_event` | 同上 | 3（`:396 :407 :454`） |
//!
//! 单模块、一边倒 ⇒ `AGENTS.md` §4「**文件名就是证据**」：原版有这个模块，我们就要有这个同名
//! `.rs`。本文件即按该证据从 `src/events.rs` 切出来的落点（T30 / `task-27`，2026-11-26）。
//!
//! # 2. 我方在这两个函数上有什么、没有什么
//!
//! | 原版函数 | 我方状态 | 落在哪 |
//! |---|---|---|
//! | `0x3d38f0` `subscribe_to_event`（名字 → 判别值） | **有**（表 + 查表端 + 登记面） | 本文件：`DISPATCH_NAME_TAGS` / `Event::from_dispatch_name` / `NAMED_VARIANT_COUNT` / [`GraphwarEventHandler::subscribe_to_event`] |
//! | `0x3d3630` `process_events`（把发件箱里的事件投给订阅者） | **有落点**（T49 从 `_scaffold` 搬回） | 本文件：[`GraphwarEventHandler::process_events`]；抽象声明是 `src/graphwar_game_client.rs` 的 `EventHost::process_events`（那是 game_client 的 trait） |
//!
//! # 2b. `GraphwarEventHandler` 的订阅表（T49 搬回来的那部分）
//!
//! ⚠️ **T49 之前**：本文件只有"名字 → 判别值"那张表，订阅表与投递泵写在
//! `src/_scaffold/root_wiring.rs` 的 `KernelBus` 里（`KernelBus::subscribe` /
//! `KernelBus::pump`）—— 违反 `AGENTS.md` §4「文件名就是证据」（原版这两条函数的
//! `panic::Location` 主文件就是**本文件**）。T36 审计（`docs/06-verification.md` (6-86.4)）把这列为第 ③ 处。
//!
//! **观测**（Linux）。`0x3d3641` 从对象首字取队列 Rc。`0x3d3770..0x3d37e5`
//! 每次弹出一个 72 B 事件并释放 RefCell 写借用，再在 `0x3d3821..0x3d3841` 取枚举判别值。
//! 外表在 +0x08，散列器在 +0x28，桶宽 56 B（`0x3d36a6`）。内表桶宽 24 B，
//! `0x3d3710..0x3d372d` 按占用位遍历、调用虚表 +0x20。Windows 2.0.60 DLL
//! `0x1800813d0` 的析构符号含 `Box<dyn FnMut(&GraphwarEvent)>`。
//! `0x3d4e15` 用全局 `0x9c10c0`（初值 1）的 32 位原子自增旧值作订阅编号。
//!
//! **推断**：用 u64 表示外键的 8 字节判别值。原源码可能写作
//! `std::mem::Discriminant<GraphwarEvent>`。仅由 x86 的 lock xadd 无法反推 Rust
//! 的 Ordering。使用同一事件的多个回调按散列表桶序运行，不保证注册顺序。
//! **差异**：只观测判别值的探针仍可注册空操作。所有回调都收同一份完整事件的引用。
//! 客户端与服务端仍在取出单条事件后显式处理未迁移的消费者。
//!
//! # 3. 判别值从哪来（`0x3d38f0` 的四道自校验）
//!
//! `0x3d38f0` 先按 `len(name) - 10` 查 25 项跳表 `0x1be9c8`，再在每条长度分支里做逐字节相等
//! 比较（两条 `pcmpeqb`；短名字走 `movabs` + `xor` 的整数比较；len = 34 走 `memcmp`），
//! 命中后把判别值 `mov $N,%ebx`。72 条名字全部解出，两道自校验都过：
//!
//! 1. 每个相等测试的字节区间并集**恰好铺满** `[0, len)`（72/72，无空洞无冲突）；
//! 2. 17 条会顺手拼一个 `Event` 前缀的分支里，写进 `+0` 的 tag word
//!    `0x8000000000000000 | N` 与 `%ebx` **完全相等**（17/17）。
//!
//! 复现：`.reference/venv/bin/python tools/event_tags.py`；逐条证据地址见
//! [`docs/07` §7](../.`docs/07` §7) §3 与下面 `DISPATCH_NAME_TAGS`
//! 的生成口径（「拿名字跟常量比」的那条指令）。
//!
//! # 4. 判别值不上线（这条仍然成立）
//!
//! 线上走的是 serde 的**外部标签 JSON**（`{"NameInfo":{…}}`），事件被写成 `{变体名: 字段}`。
//! 判别值既不出现在线路，也不出现在 replay 里（`docs/96` §4，380 份 replay 佐证）。
//! ⇒ 判别值是**内部保真**（`0x3d38f0` 的分派键），改它**不会**改变任何线格式。
//!
//! # 5. 公开路径
//!
//! `src/events.rs` 仍在 `pub use` 这两个名字，所以 `crate::events::DISPATCH_NAME_TAGS` /
//! `crate::events::NAMED_VARIANT_COUNT` / `Event::from_dispatch_name` 三条老路径**一个字都没变**
//! （调用方零改动，见 `fixtures/boundary_split_plan.txt` §2）。

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::Rc;

use crate::events::Event;
#[cfg(test)]
use crate::graphwar_event as ge;
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_event::GraphwarEvent;

/// `0x3d38f0` 里被比较的**名字**与判别值的对照（`docs/07` §7）。
///
/// 这张表是「名字 → 判别值」两侧的唯一对照：左边是 `.rodata`/立即数里逐字节
/// 重建出来的名字，右边是该分支 `mov $N,%ebx` 的立即数。
/// 按判别值升序；**长度不是 72 就是抄错了**（`tests/events.rs` 会断言）。
pub const DISPATCH_NAME_TAGS: &[(&str, Event)] = &[
    ("tick_event", Event::TickEvent),
    ("tick_request_event", Event::TickRequest),
    ("tick_reply_event", Event::TickReply),
    ("subscribe_event", Event::Subscribe),
    ("new_connection_request_event", Event::NewConnectionRequest),
    ("new_connection_event", Event::NewConnection),
    ("connection_removed_event", Event::ConnectionRemoved),
    ("connected_to_server_event", Event::ConnectedToServer),
    ("new_player_request_event", Event::NewPlayerRequest),
    ("new_bot_request_event", Event::NewBotRequest),
    ("bot_added_event", Event::BotAdded),
    ("change_team_request_event", Event::ChangeTeamRequest),
    ("remove_player_request_event", Event::RemovePlayerRequest),
    ("player_info_event", Event::PlayerInfo),
    ("entity_removed_event", Event::EntityRemoved),
    ("soldier_info_event", Event::SoldierInfo),
    ("add_soldier_request_event", Event::AddSoldierRequest),
    ("remove_soldier_request_event", Event::RemoveSoldierRequest),
    ("axis_mode_change_request_event", Event::AxisModeChangeRequest),
    ("function_mode_change_request_event", Event::FunctionModeChangeRequest),
    ("turn_mode_change_request_event", Event::TurnModeChangeRequest),
    ("time_mode_change_request_event", Event::TimeModeChangeRequest),
    ("game_name_request_event", Event::GameNameRequest),
    ("target_info_event", Event::TargetInfo),
    ("team_info_event", Event::TeamInfo),
    ("remove_team_event", Event::RemoveTeam),
    ("pos_info_event", Event::PosInfo),
    ("life_info_event", Event::LifeInfo),
    ("life_queued_death_event", Event::LifeQueuedDeath),
    ("game_name_info_event", Event::GameNameInfo),
    ("game_state_info_event", Event::GameStateInfo),
    ("game_start_request_event", Event::GameStartRequest),
    ("function_fire_request_event", Event::FunctionFireRequest),
    ("function_fire_event", Event::FunctionFire),
    ("function_update_request_event", Event::FunctionUpdateRequest),
    ("function_info_event", Event::FunctionInfo),
    ("function_active_event", Event::FunctionActive),
    ("function_points_event", Event::FunctionPoints),
    ("functions_calculated_event", Event::FunctionsCalculated),
    ("clear_obstacles_event", Event::ClearObstacles),
    ("add_obstacle_event", Event::AddObstacle),
    ("destroy_obstacle_event", Event::DestroyObstacle),
    ("queue_destroy_obstacle_event", Event::QueueDestroyObstacle),
    ("turn_info_event", Event::TurnInfo),
    ("effect_info_event", Event::EffectInfo),
    ("axis_mode_info_event", Event::AxisModeInfo),
    ("function_mode_info_event", Event::FunctionModeInfo),
    ("turn_mode_info_event", Event::TurnModeInfo),
    ("time_mode_info_event", Event::TimeModeInfo),
    ("end_of_turn_info_event", Event::EndOfTurnInfo),
    ("skin_graphics_request_event", Event::SkinGraphicsRequest),
    ("skin_graphics_info_event", Event::SkinGraphicsInfo),
    ("face_graphics_request_event", Event::FaceGraphicsRequest),
    ("face_graphics_info_event", Event::FaceGraphicsInfo),
    ("hat_graphics_request_event", Event::HatGraphicsRequest),
    ("hat_graphics_info_event", Event::HatGraphicsInfo),
    ("entity_effect_info_event", Event::EntityEffectInfo),
    ("turn_limit_info_event", Event::TurnLimitInfo),
    ("turn_count_info_event", Event::TurnCountInfo),
    ("name_request_event", Event::NameRequest),
    ("name_info_event", Event::NameInfo),
    ("color_info_event", Event::ColorInfo),
    ("game_info_event", Event::GameInfo),
    ("game_removed_event", Event::GameRemoved),
    ("rank_request_event", Event::RankRequest),
    ("rank_info_event", Event::RankInfo),
    ("lock_request_event", Event::LockRequest),
    ("lock_info_event", Event::LockInfo),
    ("chat_message_request_event", Event::ChatMessageRequest),
    ("chat_message_event", Event::ChatMessage),
    ("ban_connection_request_event", Event::BanConnectionRequest),
    ("clear_bans_request_event", Event::ClearBansRequest),
];

/// 具名变体的个数（实测口径：`0x3d38f0` 解出 72 条）。
/// **有派发名字**（`*_event`，即 `0x3d38f0` 那张表里出现过的）的变体数 = 72。
///
/// ⚠️ 与 [`crate::events::VARIANT_COUNT`] 不同：`GameHeartbeat`(63) 与 `VersionInfo`(65) **没有**
/// `*_event` 名字、也不进名字分派表（它们只被序列化上线），所以枚举有 74 个、具名派发的只有 72 个。
pub const NAMED_VARIANT_COUNT: usize = 72;

/// `Event` 的**派发名查表端** —— `0x3d38f0` 里那一长串「比名字、命中就 `mov $N,%ebx`」的重建。
///
/// 为什么这个 `impl` 块在本文件而不在 `src/events.rs`：它的唯一证据就是 `0x3d38f0`
/// （`GraphwarEventHandler::subscribe_to_event`）那条函数，`panic::Location` 落在
/// `src/graphwar_event_handler.rs`（见模块文档 §1）。Rust 允许同 crate 的 `impl` 块分居两文件，
/// 所以类型留在 `events.rs`、查表端在这里，而**调用路径 `Event::from_dispatch_name` 不变**。
impl Event {
    /// 按 `0x3d38f0` 比较的 snake_case 名字反查变体（内部派发层用）。
    pub fn from_dispatch_name(name: &str) -> Option<Event> {
        DISPATCH_NAME_TAGS
            .iter()
            .find(|(n, _)| *n == name)
            .map(|(_, e)| *e)
    }
}

// ---------------------------------------------------------------------------
// 6. `GraphwarEventHandler` 本体（T49：订阅表 + 投递泵，从 `_scaffold/root_wiring.rs` 搬回）
// ---------------------------------------------------------------------------

type PayloadCallback = Box<dyn FnMut(&GraphwarEvent)>;
type Subscribers = HashMap<u32, PayloadCallback>;

/// 队列 Rc 和按事件判别值、订阅编号索引的两层散列表。见模块文档 §2b。
#[repr(C)]
#[derive(Default)]
pub struct GraphwarEventHandler {
    queue: Rc<RefCell<GraphwarEventQueue>>,
    subscribers: HashMap<u64, Subscribers>,
}

impl std::fmt::Debug for GraphwarEventHandler {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("GraphwarEventHandler")
            .field("subscribers", &self.subscribers())
            .finish_non_exhaustive()
    }
}

impl GraphwarEventHandler {
    /// 独立探针使用私有空队列。实际客户端和服务端使用共享队列。
    pub fn new() -> Self {
        Self::default()
    }

    pub fn with_queue(queue: Rc<RefCell<GraphwarEventQueue>>) -> Self {
        Self { queue, subscribers: HashMap::new() }
    }

    /// 兼容只登记订阅名的探针及尚在事件泵外消费的模块。
    pub fn subscribe_to_event(&mut self, name: &str) -> bool {
        self.subscribe_to_payload(name, |_| {})
    }

    /// Linux 0x3d38f0 的登记路径。未识别的名字返回 false 是兼容接口的约定。
    pub fn subscribe_to_payload(
        &mut self,
        name: &str,
        callback: impl FnMut(&GraphwarEvent) + 'static,
    ) -> bool {
        let Some(event) = Event::from_dispatch_name(name) else {
            return false;
        };
        let callbacks = self.subscribers.entry(u64::from(event.wire_tag())).or_default();
        let id = crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id();
        callbacks.insert(id, Box::new(callback));
        true
    }

    /// 0x3d3770..0x3d38a4 的单次迭代。先结束队列的写借用，回调可以向同一队列追加。
    /// 将已派发的事件一并交给仍显式消费事件的客户端或服务端。
    pub fn process_next_event(&mut self) -> Option<(GraphwarEvent, bool)> {
        self.process_next_event_if(|_| true)
    }

    /// 观测宿主在派发前可略过建人请求。默认路径接受每条事件。
    pub(crate) fn process_next_event_if(
        &mut self,
        accept: impl Fn(&GraphwarEvent) -> bool,
    ) -> Option<(GraphwarEvent, bool)> {
        loop {
            let entry = self.queue.borrow_mut().get_event()?;
            if accept(&entry) {
                let subscribed = self.dispatch(&entry);
                return Some((entry, subscribed));
            }
        }
    }

    /// 处理已经出队的条目。回调可继续向同一队列追加新事件。
    pub(crate) fn dispatch(&mut self, entry: &GraphwarEvent) -> bool {
        let Some(callbacks) = self.subscribers.get_mut(&u64::from(entry.wire_tag())) else {
            return false;
        };
        for callback in callbacks.values_mut() {
            callback(entry);
        }
        true
    }

    /// 原版 0x3d3630 持续泵送至主队列为空，不动暂存缓冲。
    /// 返回的 tag 列表仅供 KernelBus 观测，每条命中事件计一次。
    pub fn process_events(&mut self) -> Vec<Event> {
        let mut delivered = Vec::new();
        while let Some((entry, subscribed)) = self.process_next_event() {
            if subscribed {
                delivered.push(entry.event());
            }
        }
        delivered
    }

    /// 以下是探针查询，不参与派发。
    pub fn subscriber_count(&self, name: &str) -> usize {
        Event::from_dispatch_name(name)
            .and_then(|event| self.subscribers.get(&u64::from(event.wire_tag())))
            .map_or(0, Subscribers::len)
    }

    /// 按编号查看注册结果。运行时仍按散列表顺序分发。
    pub fn subscriber_ids(&self, name: &str) -> Vec<u32> {
        let mut ids = Event::from_dispatch_name(name)
            .and_then(|event| self.subscribers.get(&u64::from(event.wire_tag())))
            .map(|callbacks| callbacks.keys().copied().collect::<Vec<_>>())
            .unwrap_or_default();
        ids.sort_unstable();
        ids
    }

    pub fn subscribers(&self) -> Vec<(&'static str, usize)> {
        let mut out: Vec<_> = DISPATCH_NAME_TAGS.iter().filter_map(|&(name, event)| {
            let callbacks = self.subscribers.get(&u64::from(event.wire_tag()))?;
            Some((name, callbacks.len()))
        }).collect();
        out.sort_unstable_by_key(|(name, _)| *name);
        out
    }
}

/// 仅用于展示派发名。事件泵直接按判别值查表。
pub fn dispatch_name(event: Event) -> Option<&'static str> {
    DISPATCH_NAME_TAGS.iter().find(|(_, e)| *e == event).map(|(name, _)| *name)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::mem::{offset_of, size_of};

    #[test]
    fn handler_and_subscription_bucket_layout() {
        assert_eq!(size_of::<GraphwarEventHandler>(), 56);
        assert_eq!(offset_of!(GraphwarEventHandler, queue), 0);
        assert_eq!(offset_of!(GraphwarEventHandler, subscribers), 8);
        assert_eq!(size_of::<(u64, Subscribers)>(), 56);
        assert_eq!(size_of::<(u32, PayloadCallback)>(), 24);
    }

    #[test]
    fn client_subscriptions_follow_the_linux_construction_order() {
        // The installed vtables in fixtures/manager_callbacks.tsv have size 8.
        // Check the environments stored in the event handler, including live TCP.
        let mut expected = Vec::new();
        for line in include_str!("../fixtures/game_client_truth.jsonl").lines() {
            let slot: serde_json::Value = serde_json::from_str(line).unwrap();
            if slot["op"] != "add" {
                break;
            }
            for sub in slot["subs"].as_array().unwrap() {
                let event = Event::from_dispatch_name(sub[1].as_str().unwrap()).unwrap();
                assert_eq!(event.wire_tag(), sub[0]);
                expected.push((sub[0].as_u64().unwrap(), 8));
            }
        }
        assert_eq!(expected.len(), 69);
        for endpoint in [None, Some((std::net::Ipv6Addr::LOCALHOST, 0).into())] {
            let client = crate::graphwar_game_client::GraphwarGameClient::new(endpoint, None);
            let mut actual: Vec<_> = client.event_handler.subscribers.iter()
                .flat_map(|(&tag, bucket)| bucket.iter().map(move |(&id, cb)| {
                    (id, (tag, std::mem::size_of_val(&**cb)))
                }))
                .collect();
            // Other clients can subscribe concurrently. Only compare relative order.
            actual.sort_unstable_by_key(|&(id, _)| id);
            let actual: Vec<_> = actual.into_iter().map(|(_, pair)| pair).collect();
            assert_eq!(actual, expected, "{endpoint:?}");
        }
    }

    #[test]
    fn server_connection_slots_capture_one_weak_each() {
        use crate::graphwar_game_server::GameServerData;
        let mut server = GameServerData::new(Default::default(), Default::default(), Default::default());
        server.assemble(std::net::TcpListener::bind("127.0.0.1:0").unwrap(), false);
        let mut entries: Vec<_> = server.event_handler.subscribers.iter()
            .flat_map(|(&tag, bucket)| bucket.iter().map(move |(&id, cb)| {
                (id, (tag, std::mem::size_of_val(&**cb)))
            }))
            .collect();
        entries.sort_unstable_by_key(|&(id, _)| id);
        let layout: Vec<_> = entries.into_iter().map(|(_, slot)| slot).collect();
        let expected: Vec<_> = include_str!("../fixtures/server_connection_truth.jsonl")
            .lines().take(20).flat_map(|line| {
                let manager: serde_json::Value = serde_json::from_str(line).unwrap();
                manager["subs"].as_array().unwrap().iter()
                    .map(|s| (s[0].as_u64().unwrap(), 8)).collect::<Vec<_>>()
            }).collect();
        assert_eq!(layout.len(), 88);
        assert_eq!(expected.len(), 79);
        assert_eq!(layout[..79], expected);
    }

    #[test]
    fn callback_can_append_behind_pending_events_in_the_same_pump() {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::with_queue(Rc::clone(&queue));
        let logs = [Rc::new(RefCell::new(Vec::new())), Rc::new(RefCell::new(Vec::new()))];
        for (index, log) in logs.iter().enumerate() {
            let log = Rc::clone(log);
            let queue = Rc::clone(&queue);
            assert!(handler.subscribe_to_payload("tick_event", move |entry| {
                let GraphwarEvent::Tick(ge::TickEvent { current_tick }) = *entry else {
                    panic!("wrong tag");
                };
                log.borrow_mut().push(current_tick);
                if index == 0 && current_tick == 1 {
                    queue.borrow_mut().add_event(GraphwarEvent::Tick(ge::TickEvent { current_tick: 3 }));
                }
            }));
        }
        for current_tick in [1, 2] {
            queue.borrow_mut().add_event(GraphwarEvent::Tick(ge::TickEvent { current_tick }));
        }
        queue.borrow_mut().add_event(GraphwarEvent::Tick(ge::TickEvent { current_tick: 4 }));
        queue.borrow_mut().add_event(GraphwarEvent::TickRequest(ge::TickRequestEvent {}));
        assert_eq!(handler.process_events(), [Event::TickEvent; 4]);
        for log in logs {
            assert_eq!(*log.borrow(), [1, 2, 4, 3]);
        }
        assert!(queue.borrow().is_empty());
    }
}

#[cfg(test)]
mod recorded_removal_order {
    use crate as gw2_rebuild;
    include!("../tests/support/manager_sync.rs");

    #[test]
    fn replay_the_fifteen_linux_callbacks_in_both_observed_orders() {
        exercise(62, |client, order| {
            // Subscriber IDs increase in module registration order. Keep the real
            // hashtable and callbacks, changing only their test-time visitation order.
            let callbacks = client.event_handler.subscribers.get_mut(&14).unwrap();
            let mut slots: Vec<_> = order.iter().map(|v| v.as_u64().unwrap()).collect();
            slots.sort_unstable();
            assert_eq!(callbacks.len(), 15);
            assert_eq!(slots.len(), callbacks.len());
            let mut saved = callbacks
                .iter_mut()
                .map(|(&id, callback)| {
                    (
                        id,
                        std::mem::replace(callback, Box::new(|_| unreachable!())),
                    )
                })
                .collect::<Vec<_>>();
            saved.sort_unstable_by_key(|&(id, _)| id);
            let mut by_slot: std::collections::HashMap<_, _> = slots
                .into_iter()
                .zip(saved.into_iter().map(|(_, callback)| callback))
                .collect();
            for (target, slot) in callbacks.values_mut().zip(order) {
                *target = by_slot.remove(&slot.as_u64().unwrap()).unwrap();
            }
            assert!(by_slot.is_empty());
        });
    }
}
