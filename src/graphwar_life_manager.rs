//! 生命状态、实际死亡记录与独立的待执行死亡队列。
//!
//! Windows 原版静态证据见 fixtures/windows_execution_timing_truth.json 的
//! life_manager_appendix（RVA，image base 0x180000000）：
//! * 72B manager +0x10 持 Arc<Mutex<96B LifeData>>；Data +0/+0x30 是
//!   alive: id→bool 与 actual_death_tick: id→u32 两张 48B HashMap。
//! * manager +0x18 另有 pending_deaths: tick→Vec<id>，不在共享 Data 两表内。
//! * set_queued_death 0x11b2e0/0x11b447 只追加 pending bucket 并广播 28；
//!   handle_tick_event 0x11b554/0x11b575 按 TickEvent 的精确键移除 bucket，
//!   0x11b5ad 逐 ID 调 set_alive(false, mode=1, actual_tick)，广播 LifeInfo。
//! * set_alive 0x11c098 的 mode1 写 alive 和实际死亡记录；mode!=1 在
//!   0x11c0de 删除旧实际死亡记录。排队通知本身不改变生死。
//!
//! Linux `0x454790` 构造 72 B 管理器，`0x454420` 还会从每个待执行列表
//! 稳定移除同一 ID，保留空桶。原版事件泵与锁的复算见 `tools/life_team_oracle.py`。

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::{Rc, Weak};
use std::sync::{Arc, Mutex};

use crate::events::Event;
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::weak_caller::WeakCaller;

/// Linux `0x4547f9 / 0x45484e / 0x45489f` 依次登记三个不同的回调。
pub const SUBSCRIPTIONS: [&str; 3] = ["new_connection_event", "entity_removed_event", "tick_event"];

/// `new_connection_event` 的判别值（5）。
pub const NEW_CONNECTION_EVENT_TAG: u16 = Event::NewConnection.wire_tag();
/// `entity_removed_event` 的判别值（14，闭包里不符就 `panic!()`）。
pub const ENTITY_REMOVED_EVENT_TAG: u16 = Event::EntityRemoved.wire_tag();
/// `tick_event` 的判别值（0）。
pub const TICK_EVENT_TAG: u16 = Event::TickEvent.wire_tag();
/// 发出去的 `LifeInfo` 判别值（27）。
pub const LIFE_INFO_TAG: u16 = Event::LifeInfo.wire_tag();
/// 发出去的 `LifeQueuedDeath` 判别值（28）。
pub const LIFE_QUEUED_DEATH_TAG: u16 = Event::LifeQueuedDeath.wire_tag();

/// Linux `0x51eb90` 内依次克隆这两张表（`0x4838a0` / `0x484090`）。
/// 只有第一张表参与本次弹道的目标筛选（`0x3c4024`）。
#[repr(C)]
#[derive(Debug, Default, Clone)]
pub struct GraphwarLifeData {
    /// Data +0：存活状态，不因收到排队通知而改变。
    pub alive: HashMap<u32, bool>,
    /// Data +0x30：已发生的死亡 tick，mode1 写入、mode!=1 清除。
    pub actual_death_tick: HashMap<u32, u32>,
}

/// Linux `0x454790`。工作线程只克隆 `data` 句柄，精确 tick 桶留在事件线程。
#[repr(C)]
#[derive(Debug, Default)]
pub struct GraphwarLifeManager {
    pub self_weak: Weak<RefCell<Self>>,
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    pub data: Arc<Mutex<GraphwarLifeData>>,
    pub pending_deaths: HashMap<u32, Vec<u32>>,
}

const _: () = {
    assert!(std::mem::size_of::<GraphwarLifeManager>() == 72);
    assert!(std::mem::offset_of!(GraphwarLifeManager, data) == 0x10);
    assert!(std::mem::offset_of!(GraphwarLifeManager, pending_deaths) == 0x18);
    assert!(std::mem::size_of::<GraphwarLifeData>() == 96);
    assert!(std::mem::offset_of!(GraphwarLifeData, actual_death_tick) == 0x30);
};

pub type LifeState = GraphwarLifeManager;

impl GraphwarLifeData {
    /// Windows 0x18011ab60。两张表分别取得 RandomState，见 tools/value_tables_oracle.py。
    pub fn new() -> Self {
        Self { alive: HashMap::new(), actual_death_tick: HashMap::new() }
    }

    /// 无报文写入的共用步骤。Some(actual_tick) 对应 mode1，None
    /// 对应 mode!=1。它不排队；None 必须删旧死亡记录（Windows RVA 0x11c0de）。
    pub fn set(&mut self, soldier_id: u32, alive: bool, actual_tick: Option<u32>) {
        self.alive.insert(soldier_id, alive);
        if let Some(tick) = actual_tick {
            self.actual_death_tick.insert(soldier_id, tick);
        } else {
            self.actual_death_tick.remove(&soldier_id);
        }
    }

    /// Windows 0x18011ac30。第一张表，缺键时返回 None。
    pub fn get_alive(&self, soldier_id: u32) -> Option<bool> {
        self.alive.get(&soldier_id).copied()
    }

    /// Windows 0x18011aa40。独立查询第二张表。
    pub fn get_death_tick(&self, soldier_id: u32) -> Option<u32> {
        self.actual_death_tick.get(&soldier_id).copied()
    }

    /// Windows 0x18011ab20 返回 40 B 迭代器。Mac 符号指明 Keys<u32, bool>。
    pub fn get_all_entities(&self) -> std::collections::hash_map::Keys<'_, u32, bool> {
        self.alive.keys()
    }
}

impl GraphwarLifeManager {
    /// 0x454790。虚表 0x9566d0 / 0x9566f8 / 0x956720 的 +32 槽
    /// 分别落到 0x454750 / 0x454770 / 0x454730，后两条共享 call_1。
    pub fn new(
        handler: &mut GraphwarEventHandler,
        event_queue: Rc<RefCell<GraphwarEventQueue>>,
    ) -> Rc<RefCell<Self>> {
        let manager = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                self_weak: weak.clone(),
                event_queue,
                data: Arc::new(Mutex::new(GraphwarLifeData::new())),
                pending_deaths: HashMap::new(),
            })
        });
        manager.borrow_mut().subscribe_to_events_event_handler(handler);
        manager
    }

    fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler) {
        let replay = self.self_weak.clone();
        handler.subscribe_to_event(SUBSCRIPTIONS[0], Box::new(move |_| {
            WeakCaller::call_0(replay.clone(), Self::send_all_info_events);
        }));
        let removed = self.self_weak.clone();
        handler.subscribe_to_event(SUBSCRIPTIONS[1], Box::new(move |event| {
            WeakCaller::call(removed.clone(), Self::handle_entity_removed_event, event);
        }));
        let tick = self.self_weak.clone();
        handler.subscribe_to_event(SUBSCRIPTIONS[2], Box::new(move |event| {
            WeakCaller::call(tick.clone(), Self::handle_tick_event, event);
        }));
    }

    pub fn set(&mut self, soldier_id: u32, alive: bool, actual_tick: Option<u32>) {
        self.data
            .lock()
            .unwrap()
            .set(soldier_id, alive, actual_tick);
    }

    /// 接线层取证口：取走实际死亡记录，不读取或修改 pending 队列。
    pub fn take_death_record(&mut self, soldier_id: u32) -> Option<u32> {
        self.data
            .lock()
            .unwrap()
            .actual_death_tick
            .remove(&soldier_id)
    }

    /// 旧测试取证口的兼容别名，历史名字错误；只取实际记录，绝不查询 pending。
    pub fn take_queued_death(&mut self, soldier_id: u32) -> Option<u32> {
        self.take_death_record(soldier_id)
    }

    /// 原版共享 Data 两表的规模；独立的 manager pending 表不计入。
    pub fn lens(&self) -> (usize, usize) {
        let data = self.data.lock().unwrap();
        (data.alive.len(), data.actual_death_tick.len())
    }

    /// 待执行实体总数，保留同 tick 重复追加项的计数，不是 bucket 数。
    pub fn pending_count(&self) -> usize {
        self.pending_deaths.values().map(Vec::len).sum()
    }

    /// Client LifeInfo guard (Windows RVA 0x19c182..0x19c221): scan every
    /// pending tick's ID vector, including duplicate or already-past buckets.
    pub fn has_pending_entity(&self, entity_id: u32) -> bool {
        self.pending_deaths
            .values()
            .any(|ids| ids.contains(&entity_id))
    }

    /// 对应原版 `GraphwarLifeManager::is_death_queued` 符号名别名。
    pub fn get_data(&self) -> Arc<Mutex<GraphwarLifeData>> {
        Arc::clone(&self.data)
    }

    pub fn is_death_queued(&self, entity_id: u32) -> bool {
        self.has_pending_entity(entity_id)
    }

    /// Linux `0x454b40`。mode=1 对应 Some(actual_tick)，其余清除旧记录。
    /// 写两张表用同一个锁，`0x454c52` 构造 LifeInfo 时已经释放。
    pub fn set_alive(&mut self, entity_id: u32, alive: bool, death_tick: Option<u32>) {
        self.set(entity_id, alive, death_tick);
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::LifeInfo(ge::LifeInfoEvent { entity_id, alive }));
    }

    /// 只追加 pending[death_tick] 并发 LifeQueuedDeath；不提前写 alive 或实际记录。
    /// Windows RVA 0x11b2ed 按 tick 取桶，0x11b447 向 Vec 追加实体 ID。
    pub fn set_queued_death(&mut self, soldier_id: u32, death_tick: u32) {
        self.pending_deaths
            .entry(death_tick)
            .or_default()
            .push(soldier_id);
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::LifeQueuedDeath(ge::LifeQueuedDeathEvent {
                entity_id: soldier_id,
                tick: death_tick,
            }));
    }

    /// Windows RVA 0x11b575：只移除本 TickEvent 的精确 bucket。
    /// 0x11b5ad 逐 ID 执行 set_alive(false, mode1, tick) 并广播 LifeInfo；
    /// 保留追加顺序和重复项。调用方漏过某 tick 时必须补发该 TickEvent，不能扫 <=。
    pub fn handle_tick(&mut self, tick: u32) -> Vec<u32> {
        let due = self.pending_deaths.remove(&tick).unwrap_or_default();
        for &id in &due {
            self.set_alive(id, false, Some(tick));
        }
        due
    }

    /// Linux `0x454950`。实测 1、0、2 分别表示 Some(true)、Some(false)、None。
    pub fn get_alive(&self, soldier_id: u32) -> Option<bool> {
        self.data.lock().unwrap().get_alive(soldier_id)
    }

    /// 查询已发生的死亡记录（Data +0x30），不查询未来 pending 队列。
    pub fn get_death_tick(&self, soldier_id: u32) -> Option<u32> {
        self.data.lock().unwrap().get_death_tick(soldier_id)
    }

    /// Linux `0x453c60` 的收集器与 Mac 的 Map<Keys<…>, closure#0> 对应。
    pub fn get_all_entities(&self) -> Vec<u32> {
        self.data.lock().unwrap().get_all_entities().map(|id| *id).collect()
    }

    /// Linux `0x454420`。0x4544fe 解锁后遍历所有桶，空桶等对应 Tick 再回收。
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) = event else {
            panic!()
        };
        {
            let mut data = self.data.lock().unwrap();
            data.alive.remove(entity_id);
            data.actual_death_tick.remove(entity_id);
        }
        for ids in self.pending_deaths.values_mut() {
            ids.retain(|id| id != entity_id);
        }
    }

    /// Linux `0x454020` 只取本次 tick 的桶，按原追加顺序逐条提交。
    pub fn handle_tick_event(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::Tick(ge::TickEvent { current_tick }) = event else {
            panic!()
        };
        self.handle_tick(*current_tick);
    }

    /// Linux `0x454120` 在持锁期间只重发当前状态，不重发等待中的死亡。
    pub fn send_all_info_events(&mut self) {
        let data = self.data.lock().unwrap();
        for (&entity_id, &alive) in &data.alive {
            self.event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::LifeInfo(ge::LifeInfoEvent {
                    entity_id,
                    alive,
                }));
        }
    }

    /// 仅供未挂接事件泵的独立对局与探针，不能抽空其他模块共用的队列。
    pub fn take_outbox(&mut self) -> Vec<Event> {
        self.local_outbox().drain_tags()
    }

    pub(crate) fn local_outbox(&self) -> std::cell::RefMut<'_, GraphwarEventQueue> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue.borrow_mut()
    }
}

// ---------------------------------------------------------------------------
// 状态字节（`docs/98` §1.3 的观测落成代码）
// ---------------------------------------------------------------------------
//
// `0x454950`（`graphwar_life_manager.rs`）查询 HashMap<u32, bool>，桶距 8 B，
// 返回**值里的那个 byte**；**查不到时返回 2**（反编译里 `uVar15 = CONCAT71(...,2)`）。
// 调用方 `0x463da0` 只看最低位：`test $0x1,%al`（`0x463fbb`）。
// ⇒ `1`（活）能开火；`0`（死）与 `2`（查不到 / 未上场）都不能。

/// `life_manager` 查不到该士兵时返回的状态字节（`docs/98` §1.3）。
pub const MISSING_STATE: u8 = 2;

/// "能开火吗"：只有最低位为 1 才算活（`0x454950` 的返回值 → `0x463fbb` 的 `& 1`）。
///
/// 任意奇数都算活——这是二进制里 `test $0x1` 的实际语义，不是"只有 1"。
pub const fn is_alive_byte(state: u8) -> bool {
    state & 1 != 0
}

/// `EntityDrawer::draw` 的门 1 判据（x86 `0x4b32e2` 的 `test %r14b,%r14b` / `je` 跳过）：
/// **只有 0（死）不画**。查不到（[`MISSING_STATE`] = 2）在这一处**算可画**。
///
/// ⚠️ 与 [`is_alive_byte`] **不是同一条判据**，别混用：
/// `0x463fbb`（`turn_manager` 的轮转）是 `test $0x1`（2 不算活）；
/// `0x4b32e2`（`EntityDrawer::draw` 的存活门）判的是**整个字节非零**（2 算可画）。
/// 证据：`0x4b3199 call 0x454950` → `0x4b319e mov r14d,eax` → `0x4b32e2 test r14b,r14b`。
pub const fn is_drawable_alive_byte(state: u8) -> bool {
    state != 0
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 两张表的往返 —— 期望值换成**真实抓包**里的实体与 tick。
    ///
    /// ## 真值来源（观测，真实抓包）
    ///
    /// `fixtures/protocol_death.jsonl`（sha256
    /// **`dad9fabb35f34d8fb41e8639c2fd7f77c8a1fcb9b044a7afba337bcd8981152a`**）原文：
    /// ```text
    /// {"LifeQueuedDeath":{"entity_id":231,"tick":238}}
    /// {"LifeQueuedDeath":{"entity_id":230,"tick":953}}
    /// {"EffectInfo":{"effect_id":236,…,"effect_type":"DeathEffect","start_tick":238}}
    /// {"LifeInfo":{"entity_id":231,"alive":false}}
    /// ```
    /// 这些 wire 原文钉住实体 ID、tick 和死亡特效的对应；它们没有提交前时钟，
    /// 不证明排队即死亡或 pending 的表结构。以下 raw set 测的是实际提交后的 Data 两表；
    /// 三表布局与精确提交来自 Windows appendix 的独立静态证据。
    #[test]
    fn life_table_round_trip() {
        let mut life = LifeState::default();
        assert_eq!(life.get_alive(231), None, "没记录就是未知，不默认成任何一边");
        // raw mode0 活体写入，不涉及未来队列。
        life.set(231, true, None);
        assert_eq!(life.get_alive(231), Some(true));
        assert_eq!(life.lens(), (1, 0));
        // 按真实 wire 的 ID/tick 写入实际死亡记录，raw set 不负责发送事件。
        life.set(231, false, Some(238));
        life.set(230, false, Some(953));
        assert_eq!(
            life.take_queued_death(231),
            Some(238),
            "真抓包里 231 的 tick 是 238"
        );
        assert_eq!(
            life.take_queued_death(230),
            Some(953),
            "真抓包里 230 的 tick 是 953"
        );
        assert_eq!(life.take_queued_death(231), None, "取过一次就没了");
        assert_eq!(life.get_alive(230), Some(false));
    }

    /// `docs/98` §1.3：`& 1` 为真才算活，查不到（2）与死（0）同属"不可开火"。
    #[test]
    fn only_the_low_bit_means_alive() {
        assert_eq!(MISSING_STATE, 2, "反编译里查不到时返回的字面量就是 2");
        assert!(!is_alive_byte(0));
        assert!(is_alive_byte(1));
        assert!(!is_alive_byte(2));
        assert!(is_alive_byte(3));
        assert!(!is_alive_byte(0xFE));
        assert!(is_alive_byte(0xFF));
    }

    /// `EntityDrawer::draw` 的门**不是** `& 1`：`0x4b32e2 test r14b,r14b` 只排除 0。
    ///
    /// 两条判据在"查不到（2）"这一格上分道扬镳：轮转不认它，draw 的门认它。
    #[test]
    fn draw_gate_only_excludes_zero() {
        assert!(!is_drawable_alive_byte(0), "死（0）⇒ 不画");
        assert!(is_drawable_alive_byte(1), "活（1）⇒ 画");
        assert!(
            is_drawable_alive_byte(MISSING_STATE),
            "查不到（2）在 draw 的门里算可画"
        );
        assert!(is_drawable_alive_byte(3));
        assert!(
            !is_alive_byte(MISSING_STATE),
            "但轮转那条门（test $0x1）不认 2 —— 别混用"
        );
    }
}

#[cfg(test)]
mod wiring_tests {
    use super::*;

    /// 订阅名与判别值的自校：名字表就是 `new` 里那三条 `subscribe` 的原文，
    /// 判别值必须与 `events.rs` 的 `wire_tag()` 同一个数（27 / 28 / 14 / 0 / 5）。
    #[test]
    fn subscriptions_and_tags_are_the_binary_ones() {
        assert_eq!(
            SUBSCRIPTIONS,
            ["new_connection_event", "entity_removed_event", "tick_event"]
        );
        assert_eq!(LIFE_INFO_TAG, 27);
        assert_eq!(LIFE_QUEUED_DEATH_TAG, 28);
        assert_eq!(ENTITY_REMOVED_EVENT_TAG, 14);
        assert_eq!(TICK_EVENT_TAG, 0);
        assert_eq!(NEW_CONNECTION_EVENT_TAG, 5);
        let queue = Rc::default();
        let mut handler = GraphwarEventHandler::new(Rc::clone(&queue));
        let life = GraphwarLifeManager::new(&mut handler, queue);
        assert!(SUBSCRIPTIONS
            .iter()
            .all(|name| handler.subscriber_count(name) == 1));
        assert_eq!(life.borrow().lens(), (0, 0));
    }

    /// 一次最小交互：`set_alive` → `get_alive` 读回来；事件同时进发件箱。
    #[test]
    fn set_alive_then_get_alive_round_trips() {
        let mut life = LifeState::default();
        assert_eq!(
            life.get_alive(7),
            None,
            "没记录 ⇒ 2（原版 0x454950 的返回值）"
        );
        life.set_alive(7, true, None);
        assert_eq!(life.get_alive(7), Some(true), "活了就是第一张表里的 1");
        assert_eq!(life.get_all_entities(), vec![7]);
        assert_eq!(
            life.take_outbox(),
            vec![Event::LifeInfo],
            "set_alive 发一条 LifeInfo(27)"
        );
        // 死：0 而不是"查不到"
        life.set_alive(7, false, None);
        assert_eq!(life.get_alive(7), Some(false));
        assert!(
            life.get_alive(7) != Some(true),
            "0 不能开火（test $0x1 为假）"
        );
        assert_eq!(life.event_queue.borrow().len(), 1);
    }

    /// ID/tick 保留旧真实 wire 样本；排队前后生死和实际记录以 Windows
    /// RVA 0x11b447/0x11b575/0x11b5ad 的 queue-only / exact commit 语义重排。
    /// ## 真值来源（观测，真实抓包与独立静态指令）
    ///
    /// 实体与 tick 都换成 `fixtures/protocol_death.jsonl`（sha256 `dad9fabb…`）的原文：
    /// 231 排在 **tick 238**、230 排在 **tick 953**；同一 tick 上真机还发了
    /// `DeathEffect{start_tick:238}` / `DeathEffect{start_tick:953}`。
    /// 改前这里是自造的实体 3 / tick 165。
    #[test]
    fn queued_death_is_committed_only_at_its_exact_tick() {
        let mut life = LifeState::default();
        life.set_alive(231, true, None);
        let _ = life.take_outbox();
        life.set_queued_death(231, 238);
        assert_eq!(life.get_alive(231), Some(true), "排队尚未提交，不改变活体");
        assert_eq!(life.get_death_tick(231), None);
        assert_eq!(life.take_outbox(), vec![Event::LifeQueuedDeath]);
        assert_eq!(life.handle_tick(237), Vec::<u32>::new());
        assert_eq!(life.get_alive(231), Some(true));
        assert_eq!(life.get_death_tick(231), None);
        assert_eq!(life.pending_count(), 1);
        // exact tick 提交之后才有原数值 Dead=0 和实际记录 238。
        assert_eq!(life.handle_tick(238), vec![231]);
        assert_eq!(life.get_alive(231), Some(false));
        assert_eq!(life.get_death_tick(231), Some(238));
        assert_eq!(life.get_death_tick(231), Some(238), "查询实际记录不消费它");
        assert_eq!(life.pending_count(), 0);
        assert_eq!(life.take_outbox(), vec![Event::LifeInfo]);
        assert_eq!(
            life.handle_tick(238),
            Vec::<u32>::new(),
            "同一 bucket 只提交一次"
        );
        // mode0 恢复清除历史；不是 tick 提交后擅自删实际死亡记录。
        life.set_alive(231, true, None);
        assert_eq!(life.get_death_tick(231), None);
        let _ = life.take_outbox();
        // 第二条原样本 230@953，实体与 tick 完全不变。
        life.set_alive(230, true, None);
        let _ = life.take_outbox();
        life.set_queued_death(230, 953);
        assert_eq!(life.take_outbox(), vec![Event::LifeQueuedDeath]);
        assert_eq!(life.handle_tick(952), Vec::<u32>::new());
        assert_eq!(life.get_alive(230), Some(true));
        assert_eq!(life.handle_tick(953), vec![230]);
        assert_eq!(life.get_alive(230), Some(false));
        assert_eq!(life.get_death_tick(230), Some(953));
        assert_eq!(life.take_outbox(), vec![Event::LifeInfo]);
    }

    /// 带参回调断言事件类型。新连接走 call_0，不读取载荷。
    #[test]
    fn wrong_tags_are_rejected() {
        let mut life = LifeState::default();
        life.set_alive(9, true, None);
        let removed = GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 9 });
        let tick = GraphwarEvent::Tick(ge::TickEvent { current_tick: 9 });
        use std::panic::{catch_unwind, AssertUnwindSafe};
        assert!(catch_unwind(AssertUnwindSafe(|| life.handle_tick_event(&removed))).is_err());
        assert!(
            catch_unwind(AssertUnwindSafe(|| life.handle_entity_removed_event(&tick))).is_err()
        );
        assert_eq!(life.get_alive(9), Some(true), "判别值不对时不能动表");
        life.handle_entity_removed_event(&removed);
        assert_eq!(life.get_alive(9), None);
    }

    /// 重连时每个实体一条 `LifeInfo`。
    #[test]
    fn send_all_info_events_broadcasts_one_per_entity() {
        let mut life = LifeState::default();
        life.set_alive(2, true, None);
        life.set_alive(1, false, None);
        let _ = life.take_outbox();
        life.send_all_info_events();
        assert_eq!(life.event_queue.borrow().len(), 2);
        assert_eq!(life.take_outbox(), vec![Event::LifeInfo, Event::LifeInfo]);
    }
}
