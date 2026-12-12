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
//! GraphwarLifeData 单独持有两张表，大小 96 B。LifeState 仍是对局侧拥有者，
//! 持有 data、待执行队列和出站事件。完整的 72 B 管理器仍待核对。

use std::collections::HashMap;

use crate::events::Event;

/// 一个士兵的存活状态。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum Status {
    Alive = 1,
    Dead = 0,
}

// ---------------------------------------------------------------------------
// 事件层：旧 Linux 事件锚与 Windows 三表语义的拥有所有权接线
// ---------------------------------------------------------------------------
//
// 证据一律 **x86 2026-08-28**（`.reference/steam/2026-08-28/libgraphwarrust.so`），
// 复算命令：`../.venv/bin/python tools/addr_probe.py dis <vaddr>`。
//
// **订阅 3 个**（`观测`）：`GraphwarLifeManager::new` = **`0x454790`**，体内 3 条
// `EventHandler::subscribe`（`0x3d38f0`，GOT 槽 `0x9bac88`），**按调用序**是
//
// ```text
// 0x4547f9  lea rsi,'new_connection_event'      len 0x14  handler 0x45eea0
// 0x45484e  lea rsi,'entity_removed_event'      len 0x14  handler 0x45eea0
// 0x45489f  lea rsi,'tick_event'                len 0x0a  handler 0x45eea0
// ```
//
// 三个处理器是**同一个闭包** `0x45eea0`（内部按判别值分派）——这也解释了
// `fixtures/name_to_addr.tsv` 里 3 条 `subscribe_to_events_event_handler`
// **都没有独立落点**：它们被合并了。
//
// **发出去的事件**（`观测`；tag 的写法是 `0x7fff_ffff_ffff_ffff + n`，
// 结果等于 `0x8000000000000000 | 判别值`，与 `events.rs` 的 `wire_tag()` 同一编码）：
//
// ```text
// set_alive           0x454b40  0x454c52  +0x1c → tag 0x…1b = 27 LifeInfo
//                               payload [+8]=soldier_id(u32) [+0xc]=alive(u8)
// send_all_info_events 0x454120 0x4542af  +0x1c → tag 27 LifeInfo（每实体一条）
// set_queued_death    0x453de0  0x453f6d  movabs 0x800000000000001c = 28 LifeQueuedDeath
// ```
//
// `handle_tick_event` 的 Windows 实参已在 RVA 0x11b5ad 解出：
// set_alive(entity, false, mode=1, current_tick)。精确 tick bucket 的移除与
// 实际生命提交由 handle_tick 共用实现，不再把 pending 当作死亡记录。

/// 本模块订阅的 3 个事件名（长度立即数 0x14 / 0x14 / 0x0a，见上面的文档块）。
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
    pub alive: HashMap<u32, Status>,
    /// Data +0x30：已发生的死亡 tick，mode1 写入、mode!=1 清除。
    pub actual_death_tick: HashMap<u32, u32>,
}

/// 对局拥有共享数据和独立的待执行队列。进化器只快照 data。
#[derive(Debug, Default)]
pub struct LifeState {
    pub data: GraphwarLifeData,
    /// Manager +0x18：未来精确 tick 对应的实体列表；保留追加次序和重复项。
    pub pending_deaths: HashMap<u32, Vec<u32>>,
    /// 发件箱（原版 `GraphwarEventQueue`；本 crate 用 `Vec` 承接，与别的 manager 同一口径）。
    pub outbox: Vec<Event>,
    /// 本模块订阅的事件名（`SUBSCRIPTIONS` 的副本；`new` 里写进去的那三个）。
    pub subscribed: Vec<&'static str>,
}

impl GraphwarLifeData {
    /// 原版共享 Data 的无报文写入：Some(actual_tick) 对应 mode1，None
    /// 对应 mode!=1。它不排队；None 必须删旧死亡记录（Windows RVA 0x11c0de）。
    pub fn set(&mut self, soldier_id: u32, status: Status, actual_tick: Option<u32>) {
        self.alive.insert(soldier_id, status);
        if let Some(tick) = actual_tick {
            self.actual_death_tick.insert(soldier_id, tick);
        } else {
            self.actual_death_tick.remove(&soldier_id);
        }
    }

    /// 第一张表里没有记录时按"未知"处理，不默认成存活或死亡。
    pub fn status(&self, soldier_id: u32) -> Option<Status> {
        self.alive.get(&soldier_id).copied()
    }
}

impl LifeState {
    pub fn set(&mut self, soldier_id: u32, status: Status, actual_tick: Option<u32>) {
        self.data.set(soldier_id, status, actual_tick);
    }

    pub fn status(&self, soldier_id: u32) -> Option<Status> {
        self.data.status(soldier_id)
    }

    /// 接线层取证口：取走实际死亡记录，不读取或修改 pending 队列。
    pub fn take_death_record(&mut self, soldier_id: u32) -> Option<u32> {
        self.data.actual_death_tick.remove(&soldier_id)
    }

    /// 旧测试取证口的兼容别名，历史名字错误；只取实际记录，绝不查询 pending。
    pub fn take_queued_death(&mut self, soldier_id: u32) -> Option<u32> {
        self.take_death_record(soldier_id)
    }

    /// 原版共享 Data 两表的规模；独立的 manager pending 表不计入。
    pub fn lens(&self) -> (usize, usize) {
        (self.data.alive.len(), self.data.actual_death_tick.len())
    }

    /// 待执行实体总数，保留同 tick 重复追加项的计数，不是 bucket 数。
    pub fn pending_count(&self) -> usize {
        self.pending_deaths.values().map(Vec::len).sum()
    }

    /// Client LifeInfo guard (Windows RVA 0x19c182..0x19c221): scan every
    /// pending tick's ID vector, including duplicate or already-past buckets.
    pub fn has_pending_entity(&self, entity_id: u32) -> bool {
        self.pending_deaths.values().any(|ids| ids.contains(&entity_id))
    }

    /// 对应原版 `GraphwarLifeManager::is_death_queued` 符号名别名。
    pub fn is_death_queued(&self, entity_id: u32) -> bool {
        self.has_pending_entity(entity_id)
    }

    // ---- 接线层：原版那几个入口的落地（都是对上面 `set` / `status` 的一层包装）----

    /// `new`（x86 `0x454790`）：空表 + 三个订阅名。
    pub fn new() -> Self {
        Self { subscribed: SUBSCRIPTIONS.to_vec(), ..Self::default() }
    }

    /// 对应原版三参 `GraphwarLifeManager::set_alive(entity_id, alive, death_tick)`：
    /// 写入存活表，按 `death_tick` 写入或移除实际死亡 tick 记录，随后广播 `LifeInfo`。
    pub fn set_alive_with_death_tick(
        &mut self,
        soldier_id: u32,
        alive: bool,
        death_tick: Option<u32>,
    ) {
        self.set(
            soldier_id,
            if alive { Status::Alive } else { Status::Dead },
            death_tick,
        );
        self.outbox.push(Event::LifeInfo);
    }

    /// 普通 mode0 存活更新：写 alive，删除旧实际死亡记录，再广播 LifeInfo。
    /// Windows RVA 0x11c0de 是非 mode1 的 remove_entry 分支；mode1 的
    /// 记录写入由精确 tick 提交调用 set(.., Some(actual_tick))。
    pub fn set_alive(&mut self, soldier_id: u32, alive: bool) {
        self.set_alive_with_death_tick(soldier_id, alive, None);
    }

    /// 只追加 pending[death_tick] 并发 LifeQueuedDeath；不提前写 alive 或实际记录。
    /// Windows RVA 0x11b2ed 按 tick 取桶，0x11b447 向 Vec 追加实体 ID。
    pub fn set_queued_death(&mut self, soldier_id: u32, death_tick: u32) {
        self.pending_deaths.entry(death_tick).or_default().push(soldier_id);
        self.outbox.push(Event::LifeQueuedDeath);
    }

    /// Windows RVA 0x11b575：只移除本 TickEvent 的精确 bucket。
    /// 0x11b5ad 逐 ID 执行 set_alive(false, mode1, tick) 并广播 LifeInfo；
    /// 保留追加顺序和重复项。调用方漏过某 tick 时必须补发该 TickEvent，不能扫 <=。
    pub fn handle_tick(&mut self, tick: u32) -> Vec<u32> {
        let due = self.pending_deaths.remove(&tick).unwrap_or_default();
        for &id in &due {
            self.set_alive_with_death_tick(id, false, Some(tick));
        }
        due
    }

    /// `get_alive`（x86 `0x454950`）返回的那个**状态字节**：活 `1` / 死 `0` / 查不到 `2`。
    ///
    /// 这与 `docs/98` §1.3 的观测一致（查不到时返回字面量 2），调用方只看最低位。
    pub fn get_alive(&self, soldier_id: u32) -> u8 {
        match self.status(soldier_id) {
            Some(Status::Alive) => 1,
            Some(Status::Dead) => 0,
            None => MISSING_STATE,
        }
    }

    /// 查询已发生的死亡记录（Data +0x30），不查询未来 pending 队列。
    pub fn get_death_tick(&self, soldier_id: u32) -> Option<u32> {
        self.data.actual_death_tick.get(&soldier_id).copied()
    }

    /// `get_all_entities`（x86 `0x453c60`）：第一张表的键（排序后返回，
    /// 因为原版的 `HashMap` 迭代序不可复现，排序只影响我方观察，不影响语义）。
    pub fn get_all_entities(&self) -> Vec<u32> {
        let mut ids: Vec<u32> = self.data.alive.keys().copied().collect();
        ids.sort_unstable();
        ids
    }

    /// `handle_entity_removed_event`（x86 `0x454420`）：判别值必须是 **14**，删两张表的项。
    pub fn handle_entity_removed_event(&mut self, tag: u16, entity_id: u32) -> Result<(), ()> {
        if tag != ENTITY_REMOVED_EVENT_TAG {
            return Err(());
        }
        self.data.alive.remove(&entity_id);
        self.data.actual_death_tick.remove(&entity_id);
        Ok(())
    }

    /// 保留 tag 验证与旧的 (id, actual_tick) 返回形状；实际提交只有 handle_tick 一份。
    pub fn handle_tick_event(&mut self, tag: u16, now_tick: u32) -> Result<Vec<(u32, u32)>, ()> {
        if tag != TICK_EVENT_TAG {
            return Err(());
        }
        Ok(self.handle_tick(now_tick).into_iter().map(|id| (id, now_tick)).collect())
    }

    /// `send_all_info_events`（x86 `0x454120`）：第一张表里**每个实体**发一条 `LifeInfo`，
    /// 返回 `(soldier_id, 状态字节)`（升序）。
    pub fn send_all_info_events(&mut self) -> Vec<(u32, u8)> {
        let mut out: Vec<(u32, u8)> =
            self.data.alive.iter().map(|(&id, _)| (id, self.get_alive(id))).collect();
        out.sort_unstable();
        for _ in 0..out.len() {
            self.outbox.push(Event::LifeInfo);
        }
        out
    }

    /// 取走发件箱（验收用；原版没有这个函数，事件是直接塞进 `GraphwarEventQueue` 的）。
    pub fn take_outbox(&mut self) -> Vec<Event> {
        std::mem::take(&mut self.outbox)
    }

    /// 发件箱里现在有几条。
    pub fn outbox_len(&self) -> usize {
        self.outbox.len()
    }
}

// ---------------------------------------------------------------------------
// 状态字节（`docs/98` §1.3 的观测落成代码）
// ---------------------------------------------------------------------------
//
// `0x454950`（`graphwar_life_manager.rs`）是 "HashMap<i32, 8 字节值> 查找"，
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
        assert_eq!(life.status(231), None, "没记录就是未知，不默认成任何一边");
        // raw mode0 活体写入，不涉及未来队列。
        life.set(231, Status::Alive, None);
        assert_eq!(life.status(231), Some(Status::Alive));
        assert_eq!(life.lens(), (1, 0));
        // 按真实 wire 的 ID/tick 写入实际死亡记录，raw set 不负责发送事件。
        life.set(231, Status::Dead, Some(238));
        life.set(230, Status::Dead, Some(953));
        assert_eq!(life.take_queued_death(231), Some(238), "真抓包里 231 的 tick 是 238");
        assert_eq!(life.take_queued_death(230), Some(953), "真抓包里 230 的 tick 是 953");
        assert_eq!(life.take_queued_death(231), None, "取过一次就没了");
        assert_eq!(life.status(230), Some(Status::Dead));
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
        assert!(is_drawable_alive_byte(MISSING_STATE), "查不到（2）在 draw 的门里算可画");
        assert!(is_drawable_alive_byte(3));
        assert!(!is_alive_byte(MISSING_STATE), "但轮转那条门（test $0x1）不认 2 —— 别混用");
    }
}

#[cfg(test)]
mod wiring_tests {
    use super::*;

    /// 订阅名与判别值的自校：名字表就是 `new` 里那三条 `subscribe` 的原文，
    /// 判别值必须与 `events.rs` 的 `wire_tag()` 同一个数（27 / 28 / 14 / 0 / 5）。
    #[test]
    fn subscriptions_and_tags_are_the_binary_ones() {
        assert_eq!(SUBSCRIPTIONS, ["new_connection_event", "entity_removed_event", "tick_event"]);
        assert_eq!(LIFE_INFO_TAG, 27);
        assert_eq!(LIFE_QUEUED_DEATH_TAG, 28);
        assert_eq!(ENTITY_REMOVED_EVENT_TAG, 14);
        assert_eq!(TICK_EVENT_TAG, 0);
        assert_eq!(NEW_CONNECTION_EVENT_TAG, 5);
        let life = LifeState::new();
        assert_eq!(life.subscribed, SUBSCRIPTIONS.to_vec());
        assert_eq!(life.lens(), (0, 0));
    }

    /// 一次最小交互：`set_alive` → `get_alive` 读回来；事件同时进发件箱。
    #[test]
    fn set_alive_then_get_alive_round_trips() {
        let mut life = LifeState::new();
        assert_eq!(life.get_alive(7), MISSING_STATE, "没记录 ⇒ 2（原版 0x454950 的返回值）");
        life.set_alive(7, true);
        assert_eq!(life.get_alive(7), 1, "活了就是第一张表里的 1");
        assert_eq!(life.get_all_entities(), vec![7]);
        assert_eq!(life.take_outbox(), vec![Event::LifeInfo], "set_alive 发一条 LifeInfo(27)");
        // 死：0 而不是"查不到"
        life.set_alive(7, false);
        assert_eq!(life.get_alive(7), 0);
        assert!(!is_alive_byte(life.get_alive(7)), "0 不能开火（test $0x1 为假）");
        assert_eq!(life.outbox_len(), 1);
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
        let mut life = LifeState::new();
        life.set_alive(231, true);
        let _ = life.take_outbox();
        life.set_queued_death(231, 238);
        assert_eq!(life.get_alive(231), 1, "排队尚未提交，不改变活体");
        assert_eq!(life.get_death_tick(231), None);
        assert_eq!(life.take_outbox(), vec![Event::LifeQueuedDeath]);
        assert_eq!(life.handle_tick_event(TICK_EVENT_TAG, 237), Ok(vec![]));
        assert_eq!(life.get_alive(231), 1);
        assert_eq!(life.get_death_tick(231), None);
        assert_eq!(life.pending_count(), 1);
        // exact tick 提交之后才有原数值 Dead=0 和实际记录 238。
        assert_eq!(life.handle_tick_event(TICK_EVENT_TAG, 238), Ok(vec![(231, 238)]));
        assert_eq!(life.get_alive(231), 0);
        assert_eq!(life.get_death_tick(231), Some(238));
        assert_eq!(life.get_death_tick(231), Some(238), "查询实际记录不消费它");
        assert_eq!(life.pending_count(), 0);
        assert_eq!(life.take_outbox(), vec![Event::LifeInfo]);
        assert_eq!(life.handle_tick_event(TICK_EVENT_TAG, 238), Ok(vec![]), "同一 bucket 只提交一次");
        // mode0 恢复清除历史；不是 tick 提交后擅自删实际死亡记录。
        life.set_alive(231, true);
        assert_eq!(life.get_death_tick(231), None);
        let _ = life.take_outbox();
        // 第二条原样本 230@953，实体与 tick 完全不变。
        life.set_alive(230, true);
        let _ = life.take_outbox();
        life.set_queued_death(230, 953);
        assert_eq!(life.take_outbox(), vec![Event::LifeQueuedDeath]);
        assert_eq!(life.handle_tick_event(TICK_EVENT_TAG, 952), Ok(vec![]));
        assert_eq!(life.get_alive(230), 1);
        assert_eq!(life.handle_tick_event(TICK_EVENT_TAG, 953), Ok(vec![(230, 953)]));
        assert_eq!(life.get_alive(230), 0);
        assert_eq!(life.get_death_tick(230), Some(953));
        assert_eq!(life.take_outbox(), vec![Event::LifeInfo]);
    }

    /// 判别值不对时必须报错（原版那三条闭包都带断言，`entity_removed_event` 里是 `panic!()`）。
    #[test]
    fn wrong_tags_are_rejected() {
        let mut life = LifeState::new();
        life.set_alive(9, true);
        assert_eq!(life.handle_tick_event(ENTITY_REMOVED_EVENT_TAG, 0), Err(()));
        assert_eq!(life.handle_entity_removed_event(TICK_EVENT_TAG, 9), Err(()));
        assert_eq!(life.get_alive(9), 1, "判别值不对时不能动表");
        assert_eq!(life.handle_entity_removed_event(ENTITY_REMOVED_EVENT_TAG, 9), Ok(()));
        assert_eq!(life.get_alive(9), MISSING_STATE);
    }

    /// `send_all_info_events`：每个实体一条 `LifeInfo`，返回值是真读表算出来的。
    #[test]
    fn send_all_info_events_broadcasts_one_per_entity() {
        let mut life = LifeState::new();
        life.set_alive(2, true);
        life.set_alive(1, false);
        let _ = life.take_outbox();
        assert_eq!(life.send_all_info_events(), vec![(1, 0), (2, 1)]);
        assert_eq!(life.outbox_len(), 2);
        assert_eq!(life.take_outbox(), vec![Event::LifeInfo, Event::LifeInfo]);
    }
}
