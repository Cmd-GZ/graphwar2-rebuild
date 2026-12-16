//! 回合管理器，Linux 0x463790 / Android 0x49adf8。
//!
//! 0x46f690 清空并重排出场序，但保留原玩家游标。0x463da0 从下一位开始找人，
//! 同时模式按玩家表桶序广播。源数据的布局见 [`GraphwarTurnData`]，
//! 首局与连续开局的机器码夹具见 `tools/turn_manager_oracle.py`。
//!
//! 离线 Match 与旧绘制探针仍支持 i64 ID、指定玩家和超时策略。这些接口与
//! 生产控制器分开，见 `src/_scaffold/turn_probe.rs`。

use std::cell::RefCell;
use std::collections::HashMap;
use std::rc::{Rc, Weak};
use std::sync::{Arc, Mutex};

use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event::{self as ge, GraphwarEvent};
use crate::graphwar_event_queue::GraphwarEventQueue;
use crate::graphwar_life_manager::LifeState;
use crate::graphwar_mode_manager::{GraphwarModeManager, TimeMode};
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::graphwar_player_manager::GraphwarPlayerManager;
use crate::graphwar_soldier_manager::SoldierTable;
use crate::graphwar_team_manager::{GraphwarTeam, TeamTable};
use crate::graphwar_tick_handler::GraphwarTickHandler;
use crate::weak_caller::WeakCaller;

// 保留离线 Match 和历史探针使用的接口。独立策略不参与原版模块的分派。
pub use crate::_scaffold::turn_probe::{
    life_state_of, EmptyRoster, PlayerEntry, PlayerTurns, RoundCollection, SkipReason,
    SubmitResult, Team, TurnDecision, SOLDIER_ID_NONE,
};

// ---------------------------------------------------------------------------
// 回合模式（`TurnData[+0x58]`）
// ---------------------------------------------------------------------------

/// 是回合制还是同时回合制 —— **`TurnData[+0x58]` 那个字节**（`0x4627e3` / `0x4628fc`）。
///
/// 判别值与名字（`观测`）：
///
/// ```text
/// 0x3cbf70  TurnMode::serialize  : cmp byte [r14],1
///                                  == 1 ⇒ 'SimultaneousTurns'(17 B) @0x1c18e4
///                                  != 1 ⇒ 'SequentialTurns'  (15 B) @0x1c18d5
/// ```
///
/// 两个 getter 用的是 `cmp byte [rsi+0x58], 0` + `je` ⇒ **只区分「0」与「非 0」**，
/// 所以 [`TurnMode::from_byte`] 对任何非 0 都归到 [`TurnMode::SimultaneousTurns`]
/// （照二进制，不替它拒绝未知值）。
///
/// 关卡信息 +0x39 也使用此枚举，见 `graphwar_level_manager` 的重导出。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, PartialOrd, Ord, Hash, serde::Serialize, serde::Deserialize)]
pub enum TurnMode {
    /// 顺序回合：一回合只有"当前玩家 + 它当前的那个士兵"在回合内。判别值 `0`
    /// （0x5242f0 初值）。
    #[default]
    SequentialTurns = 0,
    /// 同时回合：全部登记玩家 + 每人当前的那个士兵。判别值 `1`。
    SimultaneousTurns = 1,
}

impl TurnMode {
    /// 写进 `TurnData[+0x58]` 的那个字节。
    pub const fn byte(self) -> u8 {
        self as u8
    }

    /// 按二进制的判据读一个字节：**`0` = 顺序，非 `0` = 同时**（`0x4628fc cmp …,0`）。
    pub const fn from_byte(b: u8) -> Self {
        if b == 0 {
            TurnMode::SequentialTurns
        } else {
            TurnMode::SimultaneousTurns
        }
    }

    /// 只认 `0` / `1` 的严格版本（给"改模式"的验收入口用；二进制本身不校验）。
    pub const fn from_known_byte(b: u8) -> Option<Self> {
        match b {
            0 => Some(TurnMode::SequentialTurns),
            1 => Some(TurnMode::SimultaneousTurns),
            _ => None,
        }
    }

    /// 顺序回合？（顺序支 = 单玩家 + 单士兵）
    pub const fn is_sequential(self) -> bool {
        matches!(self, TurnMode::SequentialTurns)
    }

    /// 协议里用的名字（serde 外部表示的变体名）。
    ///
    /// **逐位**：单态 `0x3cbf70` 没有跳表（2 变体走 `cmp byte,1` + `jne`），两个变体名
    /// 都由 `Serialize` 的 `lea r?,[rip+变体名]` + `mov r32,LEN` 取用（LEN 自校验）。
    /// 见 `fixtures/struct_audit2.tsv` 的 `TurnMode` 行与 `docs/06-verification.md` (6-109.4)。
    pub fn as_str(self) -> &'static str {
        match self {
            TurnMode::SequentialTurns => "SequentialTurns",
            TurnMode::SimultaneousTurns => "SimultaneousTurns",
        }
    }

    /// 从协议名解析（= serde 的 `visit_str` 逐名字比较；未知名字 ⇒ `None`）。
    pub fn from_str(s: &str) -> Option<Self> {
        Some(match s {
            "SequentialTurns" => TurnMode::SequentialTurns,
            "SimultaneousTurns" => TurnMode::SimultaneousTurns,
            _ => return None,
        })
    }
}

/// Linux 0x463f12 的玩家表值。Android 0x3c171c 的 TurnHolder 清理循环
/// 从 ctrl-32 起步，每桶前移 40 字节，按容量 ×4 释放单位向量。
#[repr(C)]
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct TurnHolder {
    pub soldiers: Vec<u32>,
    pub current: usize,
}

impl TurnHolder {
    fn select(&mut self, alive: &mut impl FnMut(u32) -> bool) -> Option<u32> {
        // 0x463f40 / 0x464169 在检查前先移一格。全灭走完一周，游标回到原处。
        for _ in 0..self.soldiers.len() {
            self.current = self.current.wrapping_add(1) % self.soldiers.len();
            let id = self.soldiers[self.current];
            if alive(id) {
                return Some(id);
            }
        }
        None
    }
}

/// 0x5242f0 构造的 Arc<Mutex<GraphwarTurnData>>，ArcInner + 0x18 为数据起点。
/// +0x20/+0x24 分开保留 Option<u32> 两个字，包含无限时的旧值与探针传入的非规范位。
#[repr(C)]
#[derive(Debug, Default, Clone)]
pub struct GraphwarTurnData {
    pub order: Vec<u32>,
    pub current: usize,
    pub timer_on: u32,
    pub end_of_turn_tick: u32,
    pub players: HashMap<u32, TurnHolder>,
    pub mode: TurnMode,
}

impl GraphwarTurnData {
    /// 0x4627c0。顺序模式从出场序表取当前玩家，删除玩家记录不删序表槽。
    pub fn get_current_turn_players(&self) -> Vec<u32> {
        match self.mode {
            TurnMode::SequentialTurns if self.order.is_empty() => Vec::new(),
            TurnMode::SequentialTurns => vec![self.order[self.current]],
            TurnMode::SimultaneousTurns => self.players.keys().copied().collect(),
        }
    }

    /// 0x4628d0。顺序模式查不到玩家时不返回士兵，同时模式按桶序取每人游标处的值。
    pub fn get_current_turn_soldiers(&self) -> Vec<u32> {
        match self.mode {
            TurnMode::SequentialTurns if self.order.is_empty() => Vec::new(),
            TurnMode::SequentialTurns => self
                .players
                .get(&self.order[self.current])
                .map(|p| vec![p.soldiers[p.current]])
                .unwrap_or_default(),
            TurnMode::SimultaneousTurns => self
                .players
                .values()
                .map(|p| p.soldiers[p.current])
                .collect(),
        }
    }

    fn announce(&mut self, player_id: u32, soldier_id: u32) {
        self.current = find_or_append(&mut self.order, player_id);
        if soldier_id == 0 {
            self.players.remove(&player_id);
        } else {
            let player = self.players.entry(player_id).or_default();
            player.current = find_or_append(&mut player.soldiers, soldier_id);
        }
    }

    /// 0x463da0 锁内部分。由调用方提供生命查询和发布器，可单独核对扫描序列。
    pub fn rotate(
        &mut self,
        mut alive: impl FnMut(u32) -> bool,
        mut announce: impl FnMut(u32, u32),
    ) {
        match self.mode {
            TurnMode::SequentialTurns => {
                // 0x464203..0x4642ab。跳过已删除玩家与无可用士兵的玩家，最多遍历一圈。
                for _ in 0..self.order.len() {
                    self.current = self.current.wrapping_add(1) % self.order.len();
                    let id = self.order[self.current];
                    if let Some(sid) = self.players.get_mut(&id).and_then(|p| p.select(&mut alive))
                    {
                        announce(id, sid);
                        break;
                    }
                }
            }
            TurnMode::SimultaneousTurns => {
                // 0x463fd0..0x46403c 先发 0，0x464309..0x464330 在遍历后集中删除。
                let mut removed = Vec::new();
                for (&id, p) in &mut self.players {
                    match p.select(&mut alive) {
                        Some(sid) => announce(id, sid),
                        None => {
                            removed.push(id);
                            announce(id, 0);
                        }
                    }
                }
                for id in removed {
                    self.players.remove(&id);
                }
            }
        }
    }
}

fn find_or_append(values: &mut Vec<u32>, value: u32) -> usize {
    match values.iter().position(|v| *v == value) {
        Some(index) => index,
        None => {
            values.push(value);
            values.len() - 1
        }
    }
}

#[repr(C)]
#[derive(Default)]
pub struct GraphwarTurnManager {
    pub self_weak: Weak<RefCell<Self>>,
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    pub container: Weak<RefCell<GraphwarModuleContainer>>,
    pub data: Arc<Mutex<GraphwarTurnData>>,
}

const _: () = {
    assert!(std::mem::size_of::<GraphwarTurnManager>() == 32);
    assert!(std::mem::size_of::<GraphwarTurnData>() == 96);
    assert!(std::mem::size_of::<TurnHolder>() == 32);
    assert!(std::mem::offset_of!(TurnHolder, current) == 0x18);
    assert!(std::mem::offset_of!(GraphwarTurnManager, data) == 0x18);
    assert!(std::mem::offset_of!(GraphwarTurnData, current) == 0x18);
    assert!(std::mem::offset_of!(GraphwarTurnData, timer_on) == 0x20);
    assert!(std::mem::offset_of!(GraphwarTurnData, end_of_turn_tick) == 0x24);

    assert!(std::mem::offset_of!(GraphwarTurnData, players) == 0x28);
    assert!(std::mem::offset_of!(GraphwarTurnData, mode) == 0x58);
};

pub const SUBSCRIBED_EVENTS: [&str; 2] = ["new_connection_event", "entity_removed_event"];
pub type TurnManager = GraphwarTurnManager;

impl GraphwarTurnManager {
    pub fn get_data(&self) -> Arc<Mutex<GraphwarTurnData>> {
        Arc::clone(&self.data)
    }

    pub fn initialize_turns(&mut self) {
        self.initialize_players_turns();
        self.initialize_soldiers_turns();
    }

    /// 0x463790。两个 vtable 的 +0x20 指向 0x463750 与 0x463770，均捕获 Weak。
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
        let replay = self.self_weak.clone();
        handler.subscribe_to_event(SUBSCRIBED_EVENTS[0], Box::new(move |_| {
            WeakCaller::call_0(replay.clone(), Self::send_all_info_events);
        }));
        let caller = self.self_weak.clone();
        handler.subscribe_to_event(SUBSCRIBED_EVENTS[1], Box::new(move |event| {
            WeakCaller::call(caller.clone(), Self::handle_entity_removed_event, event);
        }));
    }

    /// Linux 0x463580。移除玩家表中的一项，出场序表和其他玩家的士兵表不变。
    pub fn handle_entity_removed_event(&mut self, event: &GraphwarEvent) {
        let GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id }) = event else {
            panic!()
        };
        self.data.lock().unwrap().players.remove(entity_id);
    }

    /// 0x462fe0 唯一的发布点 0x46306a，判别值 47。
    pub fn send_all_info_events(&mut self) {
        let data = self.data.lock().unwrap();
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::TurnModeInfo(ge::TurnModeInfoEvent {
                turn_mode: data.mode,
            }));
    }

    /// 0x462c10。
    pub fn get_turn_mode(&self) -> TurnMode {
        self.data.lock().unwrap().mode
    }

    /// 0x462d20。即使值未改变也发 47。
    pub fn set_turn_mode(&mut self, mode: TurnMode) {
        let mut data = self.data.lock().unwrap();
        data.mode = mode;
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::TurnModeInfo(ge::TurnModeInfoEvent {
                turn_mode: data.mode,
            }));
    }

    /// 0x4638f0。收到 TurnInfo 后把玩家和士兵游标指到公告位置。
    pub fn set_turn(&mut self, player_id: u32, soldier_id: u32) {
        let mut data = self.data.lock().unwrap();
        data.announce(player_id, soldier_id);
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::TurnInfo(ge::TurnInfoEvent {
                player_id,
                soldier_id,
            }));
    }

    /// 0x463340。
    pub fn get_current_turn_players(&self) -> Vec<u32> {
        self.data.lock().unwrap().get_current_turn_players()
    }

    /// 0x463460。
    pub fn get_current_turn_soldiers(&self) -> Vec<u32> {
        self.data.lock().unwrap().get_current_turn_soldiers()
    }

    /// 0x462b50。先查士兵，未命中再查玩家。
    pub fn is_on_turn(&self, entity_id: u32) -> bool {
        self.get_current_turn_soldiers().contains(&entity_id)
            || self.get_current_turn_players().contains(&entity_id)
    }

    /// 0x463170。此入口发送的模式只可能为 Timer1m 或 TimerInf。
    pub fn set_end_of_turn_tick(&mut self, timer_on: u32, tick: u32) {
        let mut data = self.data.lock().unwrap();
        data.timer_on = timer_on;
        data.end_of_turn_tick = tick;
        let time = if timer_on & 1 == 1 {
            TimeMode::Timer1m
        } else {
            TimeMode::TimerInf
        };
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::EndOfTurnInfo(ge::EndOfTurnInfoEvent {
                end_of_turn_tick: if timer_on as u8 == 0 { 0 } else { tick },
                time_mode: time,
            }));
    }

    /// 0x462ec0 原样返回两个字。普通 Option 输入仅有 0 和 1。
    /// 0x3dcd35 仅测最低位，0x4709d7 在服务端检查整个 eax 等于 1。
    pub fn get_end_of_turn_tick(&self) -> Option<u32> {
        let data = self.data.lock().unwrap();
        (data.timer_on & 1 != 0).then_some(data.end_of_turn_tick)
    }

    pub(crate) fn server_deadline(&self) -> Option<u32> {
        let data = self.data.lock().unwrap();
        (data.timer_on == 1).then_some(data.end_of_turn_tick)
    }

    pub fn end_of_turn_payload(&self) -> (u32, u8) {
        let data = self.data.lock().unwrap();
        let tick = if data.timer_on as u8 == 0 {
            0
        } else {
            data.end_of_turn_tick
        };
        (tick, if data.timer_on & 1 == 0 { 5 } else { 1 })
    }

    /// 0x46f9c9..0x46ff0d。先收集玩家表的键并洗牌，再锁定回合数据。
    /// 两次取键共用 0x3bea40，Mac 的 Map<Keys<u32, u32>, _> 给出两个闭包的父方法。
    pub fn initialize_players_turns(&mut self) {
        let rng = crate::_scaffold::server_scope::generator(&self.event_queue);
        self.initialize_players_turns_with_rng(&mut || rng.borrow_mut().next_u32());
    }

    /// 允许对拍器逐字重放原版洗牌和旋转，检查取随机数时的锁与借用。
    pub fn initialize_players_turns_with_rng(&mut self, next_u32: &mut impl FnMut() -> u32) {
        let manager =
            GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(&self.container).unwrap();
        let mut players: Vec<_> = manager.borrow().get_all_players().copied().collect();

        // 0x46fa7e → 0x483290。高半乘积取下标，低半超过 zone 时消耗新词。
        for n in (2..=players.len()).rev() {
            let bound = n as u32;
            let zone = (bound << bound.leading_zeros()).wrapping_sub(1);
            loop {
                let product = u64::from(next_u32()) * u64::from(bound);
                if product as u32 <= zone {
                    players.swap(n - 1, (product >> 32) as usize);
                    break;
                }
            }
        }

        // 0x46faf0 清空向量长度，保留原玩家游标。两次位置查找均取首个命中的玩家。
        let mut data = self.data.lock().unwrap();
        data.order.clear();
        while !players.is_empty() {
            let prev = players.len();
            for side in [GraphwarTeam::Team1, GraphwarTeam::Team2] {
                if let Some(i) = players.iter().position(|&pid| {
                    let teams = GraphwarModuleContainer::get_module_wk::<TeamTable>(&self.container)
                        .unwrap();
                    let team = teams.borrow().get_team(pid);
                    team == Some(side)
                }) {
                    data.order.push(players.remove(i));
                }
            }
            // 仅保护异常输入。真机样本中每名玩家都有队伍。
            if players.len() == prev {
                break;
            }
        }

        // 0x46fda3 → 0x47f700。即使只剩一人也取两个词，拼成一个标准 f64。
        let random_bits = u64::from(next_u32()) | (u64::from(next_u32()) << 32);
        let angle = (random_bits >> 11) as f64 * (1.0 / (1u64 << 53) as f64);
        let shift = (angle * data.order.len() as f64) as usize;
        data.order.rotate_left(shift);
    }

    /// 0x46ff12..0x47025d。再读一次玩家表，逐人查询士兵。只替换本次读到的键，
    /// 未读到的旧 TurnHolder 由实体移除事件处理。查询时不占用回合数据锁。
    pub fn initialize_soldiers_turns(&mut self) {
        let manager =
            GraphwarModuleContainer::get_module_wk::<GraphwarPlayerManager>(&self.container).unwrap();
        let players: Vec<_> = manager.borrow().get_all_players().copied().collect();
        for pid in players {
            let owners =
                GraphwarModuleContainer::get_module_wk::<SoldierTable>(&self.container).unwrap();
            let soldiers = owners.borrow().get_soldiers_from_owner(pid);
            let mut data = self.data.lock().unwrap();
            data.players.insert(pid, TurnHolder { soldiers, current: 0 });
        }
    }

    /// 0x463da0。0x463dbb 查生命表，在锁内选人并广播，释放后才从模块容器取时钟和模式。
    pub fn next_turn(&self) {
        let life = GraphwarModuleContainer::get_module_wk::<LifeState>(&self.container).unwrap();
        self.data.lock().unwrap().rotate(
            |sid| life.borrow().get_alive(sid) == Some(true),
            |player_id, soldier_id| {
                self.event_queue
                    .borrow_mut()
                    .add_event(GraphwarEvent::TurnInfo(ge::TurnInfoEvent {
                        player_id,
                        soldier_id,
                    }));
            },
        );
        drop(life);
        let tick =
            GraphwarModuleContainer::get_module_wk::<GraphwarTickHandler>(&self.container).unwrap();
        let now = tick.borrow().current_tick;
        let modes =
            GraphwarModuleContainer::get_module_wk::<GraphwarModeManager>(&self.container).unwrap();
        let mode = modes.borrow().time_mode;
        let mut data = self.data.lock().unwrap();
        let deadline = data.start_timer(now, mode);
        self.event_queue
            .borrow_mut()
            .add_event(GraphwarEvent::EndOfTurnInfo(ge::EndOfTurnInfoEvent {
                end_of_turn_tick: deadline.unwrap_or(0),
                time_mode: mode,
            }));
    }
}

impl GraphwarTurnData {
    /// 0x1c17a8 的六项跳表。0x4645f1 在无限时只清第一字，发出的 tick 取零。
    fn start_timer(&mut self, now: u32, mode: TimeMode) -> Option<u32> {
        let deadline = mode.seconds().map(|seconds| now.wrapping_add(seconds * 60));
        self.timer_on = u32::from(deadline.is_some());
        if let Some(tick) = deadline {
            self.end_of_turn_tick = tick;
        }
        deadline
    }
}

#[cfg(test)]
mod event_flow_tests {
    use super::*;
    use crate::events::Event;

    #[test]
    fn new_connection_announces_the_turn_mode_once() {
        let mut tm = GraphwarTurnManager::default();
        tm.set_turn(1, 10);
        tm.set_turn(2, 11);
        tm.event_queue.borrow_mut().clear();
        tm.send_all_info_events();
        assert_eq!(
            tm.event_queue.borrow_mut().drain_entries(),
            [GraphwarEvent::TurnModeInfo(ge::TurnModeInfoEvent {
                turn_mode: TurnMode::SequentialTurns,
            })]
        );
    }

    // -- T119：`set_end_of_turn_tick`（`0x463170`）--------------------------------

    /// 有截止 tick 时：`end_of_turn_tick` = 第 2 个实参，`time_mode` 判别值 = **1**。
    ///
    /// 真值来源三条指令：`0x4631be mov [r14+0x38],esi` / `0x4631c2 mov [r14+0x3c],edx`
    /// （两个 Store 的先后与落位）+ `0x4631e0 not sil` → `0x4631e3 and sil,1` →
    /// `0x4631e7 shl sil,2` → `0x4631eb inc sil`（`sil = 1` 当且仅当 arg1 是奇数）。
    #[test]
    fn set_end_of_turn_tick_keeps_the_tick_when_timed() {
        let mut tm = GraphwarTurnManager::default();
        tm.set_end_of_turn_tick(1, 3685); // Timer1m 档 + 真实报文里的那个 tick
        assert_eq!(tm.end_of_turn_payload(), (3685, 1));
        assert_eq!(tm.event_queue.borrow().len(), 1);
        assert_eq!(
            tm.event_queue.borrow_mut().drain_tags()[0],
            Event::EndOfTurnInfo,
            "tag 49（0x463212 lea rax,[r13+0x32]）"
        );
    }

    /// 无时限（第 1 个实参 = 0）时：`end_of_turn_tick` 记 **0**、`time_mode` 判别值 = **5**。
    ///
    /// 真值来源：`0x4631fe cmp byte ptr [r14+0x38],0` + `0x463203 je 0x463209` ——
    /// 第一格为 0 时**跳过** `0x463205 mov eax,dword ptr [r14+0x3c]`，于是 payload 的 u32
    /// 保持 0。这与线上真报文 `EndOfTurnInfo{end_of_turn_tick:0, time_mode:"TimerInf"}`
    /// 的样本一致（`src/_scaffold/protocol.rs` 的 `emit_end_of_turn` 用例）。
    #[test]
    fn set_end_of_turn_tick_zeroes_the_tick_when_untimed() {
        let mut tm = GraphwarTurnManager::default();
        tm.set_end_of_turn_tick(0, 3685);
        assert_eq!(
            tm.end_of_turn_payload(),
            (0, 5),
            "无限时 ⇒ tick 记 0、判别值 5"
        );
        assert_eq!(
            tm.event_queue.borrow_mut().drain_tags()[0],
            Event::EndOfTurnInfo
        );
    }

    /// 非标准输入 2 在 0x4631fe 的低字节检查中保留 tick，
    /// 在 0x4631e0 的最低位检查中产生 TimerInf。3 也保留 tick，产生 Timer1m。
    #[test]
    fn set_end_of_turn_tick_uses_the_low_bit_for_the_mode_but_byte_zero_for_the_tick() {
        let mut tm = GraphwarTurnManager::default();
        tm.set_end_of_turn_tick(2, 100);
        assert_eq!(
            tm.end_of_turn_payload(),
            (100, 5),
            "偶 ⇒ 判别值 5，但第 1 格非 0 ⇒ tick 保留"
        );
        assert_eq!(tm.server_deadline(), None);
        tm.set_end_of_turn_tick(3, 200);
        assert_eq!(tm.get_end_of_turn_tick(), Some(200));
        assert_eq!(tm.server_deadline(), None);
        assert_eq!(tm.end_of_turn_payload(), (200, 1), "奇 ⇒ 判别值 1");
        assert_eq!(tm.event_queue.borrow().len(), 2);
    }
}
