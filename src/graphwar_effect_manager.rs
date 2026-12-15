//! 瞬时特效的**登记 + 超期回收**：`GraphwarEffectManager`。
//!
//! 本模块回答三件事：**特效是怎么被登记的**（注册表 + 广播）、**一条特效活多久**、
//! **`EffectType` 的四个判别值**。**画**不在本模块（那是 `effect_drawer.rs`，
//! `docs/16` §18）；**死亡时发哪个特效也**不在本模块（见 §5 与
//! `docs/16-client.md` §29 的结论）。
//!
//! 证据分级沿用仓库约定：**逐位验证** / **观测**（能指到地址或字节）/ **推断** / **未知**。
//! 地址一律写 **vaddr**（Ghidra = vaddr + `0x100000`）。arm64 侧地址来自未 strip 的
//! 2.0.60 `libgraphwarrust.so` 的 `.symtab`（源码级函数名**就是符号名**），
//! x86 侧地址来自 `.eh_frame` FDE 函数边界 + `panic::Location` 锚。
//!
//! 〔观测〕Windows 保留按编号写入、自动取号与按编号借用三个入口，
//! 见 tools/manager_identity.py。以下 x86 地址均指 Linux。
//!
//! ## 1. ELF 函数清单
//!
//! | 函数 | arm64 vaddr / 字节 | x86 vaddr / 字节 | 职责 | 等级 |
//! |---|---|---|---|---|
//! | `new` | `0x40bc0c` / 456 | `0x519ba0` / 478（`0x517cfa` 调用） | 建表 + 订阅 `tick_event` | 观测 |
//! | `add_effect` | `0x40bb20` / 192 | **无独立函数**：内联进 `0x472470` / `0x476a20`（`:87:26`） | 登记一条特效 + 广播 `EffectInfo` | 观测 |
//! | `tick` | `0x40bdd4` / 424 | `0x519d80` / 442（`:103:105`、`:104:41`） | 扫表、删掉超期的记录 | 逐位 |
//! | `subscribe` 闭包 | `0x40bbe0` / 44 | `0x519b80` / 29 | `WeakCaller::call_0` → [`GraphwarEffectManager::tick`] | 观测 |
//! | `EffectType::deserialize` | `0x40b834` / 748 | 无锚 | serde 变体名 → 判别值 | 逐位 |
//!
//! 〔观测〕`tools/manager_constructor_oracle.py` 执行两端客户端构造。第 14 槽
//! `0x519ba0` / `0x40bc0c` 返回的 Rc 分别传给 `0x469630` / `0x49f0b8`。
//! 原版 Linux 回调 `0x519b80 → 0x3d2fb0 → 0x519d80` 不转交事件。
//!
//! `add_effect` 与 `tick` 的归属靠**同一枚 `panic::Location`** 定死：
//! arm64 `0x40bb20` 引用 `graphwar_effect_manager.rs:87:26`，x86 侧同一枚
//! `:87:26`（`.data.rel.ro 0x962940`）只被 `0x472470` / `0x476a20` 引用 ⇒
//! 那两处均为内联副本。Windows 0x190520 在取号后调用 0x190270。
//! `tick` 的两枚锚（`:103:105` / `:104:41`）在两侧都落在同一个函数上。
//!
//! ## 2. 数据结构（逐位）
//!
//! ```text
//! Rc<RefCell<GraphwarEffectManager>>              ; 分配 0x60 = 0x18 头 + 0x48 值
//!   值 +0x00 : Weak<RefCell<GraphwarEffectManager>>
//!   值 +0x08 : Rc<RefCell<GraphwarEventQueue>>     ; 广播出口（add_event 的 x0 = +0x18）
//!   值 +0x10 : Weak<RefCell<GraphwarModuleContainer>>   ; tick 里取值用
//!   值 +0x18 : HashMap<u32 /*effect_id*/, EffectState>   ; RawTable 0x20 + RandomState 0x10
//! EffectState = { pos_x: f64, pos_y: f64, start_tick: u32, effect_type: u8 }  ; 0x18 字节
//! ```
//!
//! 表项步长 **0x20**：键 `u32` 在 +0、值在 +8（`HashMap::insert` 的
//! `x2 = 值指针` 与 `tick` 里 `asr #5` 的步长两处独立印证）。
//!
//! ## 3. `add_effect`：登记 + 广播（逐位）
//!
//! 形参顺序（ARM64 寄存器实测）：`add_effect(&self, effect_id: u32 /*w1*/,
//! pos: &(f64, f64) /*x2*/, effect_type: u8 /*w3*/, start_tick: u32 /*w4*/)`。
//!
//! 1. `HashMap::insert(&mut self.effects, effect_id, EffectState{…})`（`0x40bb64`）；
//! 2. 组装 `GraphwarEvent`（72 字节，`0x40bb80`–`0x40bb90`）：
//!    `+0x00` = `0x800000000000002C` = **判别值 44 = `EffectInfo`**，
//!    `+0x08/+0x10` = `pos_x/pos_y`（f64），`+0x18` = `effect_id`，
//!    `+0x1c` = `start_tick`，`+0x20` = `effect_type`（u8）；
//! 3. `GraphwarEventQueue::add_event(&queue, event)`（`0x3d7a40`）。
//!
//! 载荷偏移与 `graphwar_audio_control::effect_info_event`（客户端按 `+0x20` 的 u8
//! 选音效，`docs/16` §27）**逐字节吻合** ⇒ 这 72 字节的布局是双向确认的。
//!
//! ## 4. `tick`：**3600 tick** 后回收（逐位）
//!
//! ```text
//! now = get_module_wk(self + 0x10)?.borrow()[+0x58] as u32     ; 当前 tick
//! for (effect_id, data) in effects:
//!     if data.start_tick.wrapping_add(3600) <= now { 删除该项，更新控制字节与计数 }
//! ```
//!
//! * `+3600` 是立即数 `add w0, w0, #0xe10`（`0x40bea4`）；
//! * 桶首是键，桶 +8 是值，桶 +24 是 `start_tick`（值 +16）。Linux `0x519e6c`
//!   读取桶尾前八字节处的 u32，Android `0x40bea0` 读取相同字段。
//! * `0x519e73..0x519e75` 按无符号数比较。加法在 u32 内回绕。
//! * 删除只动表和 `items` 计数，**不发任何事件**（`tick` 里没有 `add_event`）。
//!
//! 按 60 Hz，登记记录的寿命为 60 秒。绘制的过期判据另见 `effect_drawer.rs`。
//! 此管理器只订阅时钟，连接时没有补发这些登记记录的回调。
//!
//! ## 5. 死亡时发哪个特效：**不在这里**（观测）
//!
//! `add_effect` 接受调用方选定的类型。Linux `0x441fd0` 的四个调用点见
//! `tools/value_sites.py`，Android 独立入口见 `0x40bb20`。
//!
//! * `execute_results` 先为爆炸分配 ID（`0x472930 → 0x472977`）。死亡效果按实体号
//!   查类型（Android `0x4a8b8c..0x4a8c50`），查不到则略过。命中后另取新 ID
//!   （Linux `0x472d9f → 0x472de7`，事件载荷 `0x472e1a`）。
//! * `handle_entity_removed_event` 的存活士兵处理使用 `Death`（`0x476cd1`）。
//! * 客户端远程事件入口 `0x3e3bba` 保存收到的记录。
//!
//! ## 6. `EffectType` 的四个判别值（逐位）
//!
//! `.rodata 0x19caf8` 起是**首尾相接**的四个变体名 + `tick_event`：
//!
//! ```text
//! 0x19caf8 ExplosionEffect (15)     ← 0
//! 0x19cb07 DeathEffect     (11)     ← 1
//! 0x19cb12 SparkEffect     (11)     ← 2
//! 0x19cb1d AshEffect       ( 9)     ← 3
//! 0x19cb26 tick_event      (10)     ← 订阅名，正好接在 AshEffect 后面
//! ```
//!
//! `deserialize`（`0x40b834`）只做一件事：①跳过空白；②按字节集合闸
//! （`(1<<c) & 0x1_00002600`）确认首字符属于 `{E,D,S,A}`；③对整串做 `memcmp`
//! 式比较，命中后写判别值。名串与判别值的**顺序一致**，且客户端侧
//! `graphwar_audio_control` 用 `0/1/2` 分别选 `explosion/squash/spark.mp3`，
//! 两条独立证据互补 ⇒ 0..3 就是枚举声明顺序。
//!
//! ## 7. 跨平台依据
//!
//! 〔观测〕`tools/value_tables_oracle.py` 在模块表中登记 GraphwarTickHandler，再走
//! 原版订阅回调。只给非空表读取时钟值，事件载荷与时钟相反时仍按时钟判定。
//! 〔观测〕Mac 的类型名 `EffectState` 与绘制层的 `effect_drawer::EffectData` 各有
//! 自己的插入特化。〔推断〕下方字段名按 EffectInfo 命名，原声明拼法未知。

use std::collections::HashMap;

use crate::events::Event;

/// `EffectType` 的变体名（**声明顺序 = 判别值**，见模块文档 §6）。
///
/// 判别值 `0..=3` 与 `.rodata 0x19caf8` 的串顺序一致，也与客户端音效分支
/// （`graphwar_audio_control::effect_info_event`）一致。
pub const EFFECT_TYPE_VARIANTS: [&str; 4] = [
    "ExplosionEffect",
    "DeathEffect",
    "SparkEffect",
    "AshEffect",
];

/// 一条瞬时特效的类型（`docs/07` §5 的 `enum(str)`）。
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[repr(u8)]
pub enum EffectType {
    /// 弹道停止 / 命中处的爆炸。`execute_results` 里用自增 id 的那条。
    #[serde(rename = "ExplosionEffect")]
    Explosion = 0,
    /// 士兵死亡。正常结算时按登记类型选择，移除所有者时可直接生成（见 §5）。
    #[serde(rename = "DeathEffect")]
    Death = 1,
    /// 火花（靶子等实体的默认效果）。
    #[serde(rename = "SparkEffect")]
    Spark = 2,
    /// 灰烬（`docs/141` 里 19 例「死亡块整块是 AshEffect」的来源）。
    #[serde(rename = "AshEffect")]
    Ash = 3,
}

impl EffectType {
    /// 判别值（`u8`，与 `.rodata` 变体名顺序一致）。
    pub const fn code(self) -> u8 {
        self as u8
    }

    /// 由判别值反查；`>= 4` 返回 `None`（原版 `deserialize` 到这一步就报错了）。
    pub const fn from_code(code: u8) -> Option<EffectType> {
        match code {
            0 => Some(EffectType::Explosion),
            1 => Some(EffectType::Death),
            2 => Some(EffectType::Spark),
            3 => Some(EffectType::Ash),
            _ => None,
        }
    }

    /// `EffectType` 在 serde 里的名字（`"ExplosionEffect"` 等）。
    pub const fn name(self) -> &'static str {
        EFFECT_TYPE_VARIANTS[self as usize]
    }
}

/// 特效记录的寿命：`3600` tick（`add w0, w0, #0xe10`，模块文档 §4）。
pub const EFFECT_LIFETIME_TICKS: u32 = 3600;

/// 一条特效的登记内容（`HashMap` 的值，`0x18` 字节；键是 `effect_id`）。
#[derive(Debug, Clone, Copy, PartialEq)]
#[repr(C)]
pub struct EffectState {
    pub pos_x: f64,
    pub pos_y: f64,
    /// `EffectInfo.start_tick`。`tick` 用它判超期。
    pub start_tick: u32,
    pub effect_type: EffectType,
}

/// `EffectInfo`（判别值 **44**）的载荷，字段顺序与 72 字节事件一致。
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct EffectInfo {
    pub pos_x: f64,
    pub pos_y: f64,
    pub effect_id: u32,
    pub start_tick: u32,
    pub effect_type: EffectType,
}

impl EffectInfo {
    /// 事件的判别值（与 `crate::events::Event::EffectInfo` 同一数字，测试会互校）。
    pub const TAG: u16 = Event::EffectInfo.wire_tag();
}

use std::cell::RefCell;
use std::rc::{Rc, Weak};

use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::weak_caller::WeakCaller;

/// 〔观测〕Linux `0x519ba0`。头部三个指针和数据表共 72 B。
#[repr(C)]
#[derive(Debug, Default)]
pub struct GraphwarEffectManager {
    self_weak: Weak<RefCell<Self>>,
    event_queue: Rc<RefCell<GraphwarEventQueue>>,
    container: Weak<RefCell<GraphwarModuleContainer>>,
    effects: HashMap<u32, EffectState>,
}

const _: () = {
    assert!(std::mem::size_of::<EffectState>() == 24);
    assert!(std::mem::offset_of!(EffectState, pos_y) == 8);
    assert!(std::mem::offset_of!(EffectState, start_tick) == 16);
    assert!(std::mem::offset_of!(EffectState, effect_type) == 20);
    assert!(std::mem::size_of::<GraphwarEffectManager>() == 72);
    assert!(std::mem::offset_of!(GraphwarEffectManager, effects) == 0x18);
};

impl GraphwarEffectManager {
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
                effects: Default::default(),
            })
        });
        manager.borrow_mut().subscribe_to_events_event_handler(handler);
        manager
    }

    fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler) {
        let tick = self.self_weak.clone();
        handler.subscribe_to_event(Self::SUBSCRIPTION, Box::new(move |_| {
            WeakCaller::call_0(tick.clone(), Self::tick);
        }));
    }

    pub const SUBSCRIPTION: &'static str = "tick_event";

    /// 0x519b80 → 0x519d80。call_0 不传事件值，0x519dd4 从时钟 Rc 盒 +0x58 读。
    pub fn tick(&mut self) {
        let clock = GraphwarModuleContainer::get_module_wk::<
            crate::graphwar_tick_handler::GraphwarTickHandler,
        >(&self.container)
        .unwrap();
        let clock = clock.borrow();
        // 0x519dc3 空表跳过，0x519e6c..0x519e75 是 u32 回绕加和无符号比较。
        self.effects.retain(|_, state| {
            state.start_tick.wrapping_add(EFFECT_LIFETIME_TICKS) > clock.current_tick()
        });
    }

    /// Windows 0x190520。取号后调用带 effect_id 的 0x190270。
    pub fn add_new_effect(
        &mut self,
        pos: (f64, f64),
        effect_type: EffectType,
        start_tick: u32,
    ) -> u32 {
        let effect_id = crate::graphwar_id_maker::GraphwarIdMaker::get_unique_id();
        self.add_effect(effect_id, pos, effect_type, start_tick);
        effect_id
    }

    /// 登记一条特效并广播 `EffectInfo`（arm64 `0x40bb20`，模块文档 §3）。
    ///
    /// 形参顺序照 ARM64 寄存器：`effect_id` → `pos` → `effect_type` → `start_tick`。
    pub fn add_effect(
        &mut self,
        effect_id: u32,
        pos: (f64, f64),
        effect_type: EffectType,
        start_tick: u32,
    ) {
        self.effects.insert(
            effect_id,
            EffectState {
                pos_x: pos.0,
                pos_y: pos.1,
                start_tick,
                effect_type,
            },
        );
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::EffectInfo(ge::EffectInfoEvent {
                effect_id,
                pos_x: pos.0,
                pos_y: pos.1,
                effect_type,
                start_tick,
            }));
    }

    /// 最近一次广播的 `EffectInfo` 载荷（测试与上层装配用；原版没有这个函数）。
    pub fn last_effect_info(&self, effect_id: u32) -> Option<EffectInfo> {
        let d = self.get_effect(effect_id)?;
        Some(EffectInfo {
            pos_x: d.pos_x,
            pos_y: d.pos_y,
            effect_id,
            start_tick: d.start_tick,
            effect_type: d.effect_type,
        })
    }

    /// Windows 0x190440。返回桶首 +8 的状态地址，缺项返回空指针。
    pub fn get_effect(&self, effect_id: u32) -> Option<&EffectState> {
        self.effects.get(&effect_id)
    }

    /// 表长（原版是 `RawTable.items`）。
    pub fn len(&self) -> usize {
        self.effects.len()
    }

    pub fn is_empty(&self) -> bool {
        self.effects.is_empty()
    }

    /// 仅供独立测试取走私有队列。
    pub fn take_outbox(&mut self) -> Vec<Event> {
        self.local_outbox().drain_tags()
    }

    pub(crate) fn local_outbox(&self) -> std::cell::RefMut<'_, GraphwarEventQueue> {
        assert_eq!(self.self_weak.strong_count(), 0);
        self.event_queue.borrow_mut()
    }

    /// 队列长度。
    pub fn outbox_len(&self) -> usize {
        self.event_queue.borrow().len()
    }
}

#[cfg(test)]
mod event_flow_tests {
    use super::*;

    /// 订阅方向：`new`（`0x519ba0`）只有一条 `subscribe`（`0x519ca5`，名字 `tick_event`，len `0xa`）。
    #[test]
    fn new_registers_the_single_observed_subscription() {
        let m = GraphwarEffectManager::default();
        let mut handler = GraphwarEventHandler::default();
        let bound =
            GraphwarEffectManager::new(&mut handler, Default::default(), Default::default());
        assert_eq!(std::rc::Rc::weak_count(&bound), 2);
        assert_eq!(handler.subscriber_count("tick_event"), 1);
        assert_eq!(handler.subscribers().len(), 1);
        assert_eq!(m.outbox_len(), 0);
    }

    /// `add_effect` 发 `EffectInfo`(44)，订阅回调依赖时钟，不另发事件。
    #[test]
    fn add_effect_emits_but_tick_does_not() {
        let queue = Rc::default();
        let mut handler = GraphwarEventHandler::new(Rc::clone(&queue));
        let c = Rc::new(RefCell::new(GraphwarModuleContainer::new()));
        let clock = Rc::new(RefCell::new(crate::graphwar_tick_handler::GraphwarTickHandler::default()));
        c.borrow_mut().add_module(clock.clone());
        let manager = GraphwarEffectManager::new(&mut handler, queue.clone(), Rc::downgrade(&c));
        let mut m = manager.borrow_mut();
        m.add_effect(9006, (1.5, -2.5), EffectType::Death, 100);
        assert_eq!(queue.borrow_mut().drain_tags(), vec![Event::EffectInfo]);
        assert_eq!(Event::EffectInfo.wire_tag(), 44);
        // 读回写进去的值
        let info = m.last_effect_info(9006).expect("刚写进去的特效");
        assert_eq!((info.effect_id, info.pos_x, info.pos_y, info.start_tick), (9006, 1.5, -2.5, 100));
        drop(m);
        for (now, payload, remains) in [(3699, u32::MAX, true), (3700, 0, false)] {
            clock.borrow_mut().current_tick = now;
            queue.borrow_mut().add_event(GraphwarEvent::Tick(ge::TickEvent { current_tick: payload }));
            assert_eq!(handler.process_observed(), vec![Event::TickEvent]);
            assert_eq!(manager.borrow().get_effect(9006).is_some(), remains);
            assert!(queue.borrow().is_empty());
        }
    }
}
