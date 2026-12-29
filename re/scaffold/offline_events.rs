//! 离线 Match 脚本记录事件名和收发次数。实时房间走共享 GraphwarEventQueue。

use crate::_scaffold::events::Event;
use crate::_scaffold::offline_match::OfflineMatch;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::_scaffold::re_meta::graphwar_game_state_manager::SUBSCRIBED_EVENTS;
use crate::graphwar_life_manager::LifeState;
use crate::_scaffold::shot_settle::Target;

/// Direct state access for standalone replay and match checks.
impl LifeState {
    pub fn set(&mut self, soldier_id: u32, alive: bool, actual_tick: Option<u32>) {
        self.data
            .lock()
            .unwrap()
            .set(soldier_id, alive, actual_tick);
    }

    /// Removes and returns the committed death tick for `soldier_id` without touching `pending_deaths`.
    pub fn take_death_record(&mut self, soldier_id: u32) -> Option<u32> {
        self.data
            .lock()
            .unwrap()
            .actual_death_tick
            .remove(&soldier_id)
    }

    /// Compatibility alias for [`Self::take_death_record`].
    pub fn take_queued_death(&mut self, soldier_id: u32) -> Option<u32> {
        self.take_death_record(soldier_id)
    }

    /// Returns the counts of tracked entities and committed deaths.
    pub fn lens(&self) -> (usize, usize) {
        let data = self.data.lock().unwrap();
        (data.alive.len(), data.actual_death_tick.len())
    }

    /// Total number of queued death entries across all tick buckets, including duplicates.
    pub fn pending_count(&self) -> usize {
        self.pending_deaths.values().map(Vec::len).sum()
    }

    pub fn has_pending_entity(&self, entity_id: u32) -> bool {
        self.is_death_queued(entity_id)
    }

    /// Return the due IDs to offline predictors while running the normal tick callback.
    pub fn handle_tick(&mut self, tick: u32) -> Vec<u32> {
        let due = self.pending_deaths.get(&tick).cloned().unwrap_or_default();
        self.handle_tick_event(&GraphwarEvent::Tick(ge::TickEvent { current_tick: tick }));
        due
    }

    /// Drains local outbox event tags when used standalone without a live event pump.
    pub fn take_outbox(&mut self) -> Vec<Event> {
        self.local_outbox().drain_tags()
    }

    pub(crate) fn local_outbox(&self) -> std::cell::RefMut<'_, GraphwarEventQueue> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue.borrow_mut()
    }
}

/// 位置和存活状态必须同时移除。原版生命管理器 0x454420 还会取消待处理的死亡。
/// 原始回放已包含玩家移除后 0x4556d0 产生的各士兵 ID，逐条消费，避免重复派发。
pub(super) fn remove_from_field(soldiers: &mut Vec<Target>, life: &mut LifeState, entity_id: u32) {
    soldiers.retain(|target| target.id != i64::from(entity_id));
    life.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }));
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct GsmEvents {
    /// `new` 里 7 条 `subscribe_to_event` 的落地（顺序 = 调用序）。
    pub subscribed: Vec<&'static str>,
    /// 发件箱：**我方真的发出去**的报文判别值（载荷由业务方法返回）。
    pub outbox: Vec<Event>,
    /// 入件：处理器被调用时记一条（= 原版"事件到了这个处理器"那一步）。
    pub delivered: Vec<Event>,
}

impl Default for GsmEvents {
    fn default() -> Self {
        Self::new()
    }
}

impl GsmEvents {
    /// 空发件箱 + 7 条订阅（= 原版 `new` 做的同一件事）。
    pub fn new() -> Self {
        Self {
            subscribed: SUBSCRIBED_EVENTS.iter().map(|s| s.name).collect(),
            outbox: Vec::new(),
            delivered: Vec::new(),
        }
    }

    /// 记一条"事件送到处理器"（入方向）。
    pub fn deliver(&mut self, event: Event) {
        self.delivered.push(event);
    }

    /// 记一条"处理器发出去"（发方向）。
    pub fn publish(&mut self, event: Event) {
        self.outbox.push(event);
    }

    /// 取走发件箱（与原版 `GraphwarEventQueue` 的"取空"同口径）。
    pub fn take_outbox(&mut self) -> Vec<Event> {
        std::mem::take(&mut self.outbox)
    }

    /// 发件箱里有几条。
    pub fn outbox_len(&self) -> usize {
        self.outbox.len()
    }

    /// 入件记了几条。
    pub fn delivered_len(&self) -> usize {
        self.delivered.len()
    }
}

impl OfflineMatch {
    pub fn handle_tick(&mut self, now_tick: i64) -> Vec<String> {
        self.events.deliver(Event::TickEvent);
        let (mut due, holes) = self.drain_tick(now_tick);
        for _ in &due {
            self.events.publish(Event::LifeInfo);
        }
        for _ in &holes {
            self.events.publish(Event::DestroyObstacle);
        }
        due.extend(holes);
        due
    }

    /// 单个士兵的特效登记。所有者到士兵的展开由 replaydiff::InputRoster 完成。
    pub fn note_skin_graphics(&mut self, id: i64, graphics_str: &str) -> bool {
        self.events.deliver(Event::SkinGraphicsInfo);
        match u32::try_from(id) {
            Ok(eid) => self.entity_effects.apply_skin_graphics(eid, graphics_str),
            Err(_) => false,
        }
    }

    pub fn handle_entity_removed(&mut self, id: i64) {
        self.events.deliver(Event::EntityRemoved);
        if let Ok(eid) = u32::try_from(id) {
            remove_from_field(&mut self.soldiers, &mut self.life, eid);
            self.turns.handle_entity_removed_event(id);
            self.teams.remove(&id);
            self.targets.remove(&id);
            self.entity_effects
                .handle_entity_removed_event(&GraphwarEvent::EntityRemoved(
                    ge::EntityRemovedEvent { entity_id: eid },
                ));
        }
    }

    pub fn subscribed_events(&self) -> &[&'static str] {
        &self.events.subscribed
    }

    pub fn take_outbox(&mut self) -> Vec<Event> {
        self.events.take_outbox()
    }

    pub fn outbox_len(&self) -> usize {
        self.events.outbox_len()
    }

    pub fn delivered_events(&self) -> &[Event] {
        &self.events.delivered
    }
}
