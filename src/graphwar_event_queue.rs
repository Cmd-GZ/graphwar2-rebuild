//! 原版 `src/graphwar_event_queue.rs` —— **全游戏的发件箱**（"为什么它不在 25 个
//! manager 的注册表里"的答案）。
//!
//! ## 定案（2026-11-07，`docs/16-client.md` §30.3）
//!
//! 它**不是 manager**，所以不在 `GraphwarModuleContainer` 那张
//! `HashMap<TypeId, Rc<dyn Any>>` 里（`docs/02-module-map.md` §22）。
//! 它的持有者是 **`GraphwarGameClient`**：
//!
//! ```text
//! graphwarrust::graphwar_game_client::GraphwarGameClient::new +0xcdc
//!     → core::ptr::drop_in_place<core::cell::RefCell<GraphwarEventQueue>>
//!     （drop 路径落在 new 的恐慌清理段里 ⇒ 说明 `Rc<RefCell<GraphwarEventQueue>>`
//!       是 GameClient::new 里构造的局部量）
//! ```
//!
//! 其他持有者需逐一核实。至少 `GraphwarFunctionManager`、`GraphwarPlanePosManager`
//! 和 `FunctionHistoryRecorder` 持有队列 Rc。见各模块构造/析构指令，不能从一个
//! `drop_in_place<Weak<…>>` 符号推及全部管理器。
//!
//! ## 它是"唯一出口"：`add_event` 的调用面
//!
//! arm64 2.0.60 的 `bl` 图里，`GraphwarEventQueue::add_event`（`0x3d7a40`，276 字节）
//! 有 **200 余个**直接调用点，覆盖几乎每个 manager 的每个 `set_*` / `handle_*` /
//! `send_all_info_events`：
//! `graphwar_game_state_manager`（`start_game` / `set_state` / `request_*_mode_change` /
//! `add_soldier_to_player` / `execute_results` / `fire_functions` …）、
//! `graphwar_function_manager`、`graphwar_life_manager`、`graphwar_team_manager`、
//! `graphwar_player_manager`、`graphwar_soldier_manager`、`graphwar_turn_manager`、
//! `graphwar_obstacle_manager`、`graphwar_mode_manager`、`graphwar_color_manager`、
//! `graphwar_graphics_manager`、`graphwar_game_client`、`graphwar_game_server`、
//! `graphwar_remote_event_handler`、`graphwar_setup_control` …
//!
//! ## 主队列与暂存区（观测，Linux 2.0.60）
//!
//! * `0x3d3530` 检查 +0x38，0 时将 72 B 的事件放入 +0x00 的 VecDeque，
//!   1 时追加到 +0x20 的 Vec。`0x3d3630` 只从主队列读。
//! * `0x3d3410` 从 +0x30 读暂存条数，按原顺序逐条克隆（`0x3d34ae`），
//!   追加到主队列后将暂存长度清零并析构原条目（`0x3d34d6..0x3d34ff`）。
//!   它不改缓冲开关，不操作网络。见 `tools/event_queue_oracle.py` 与 `tools/function_manager_oracle.py`。
//! * 构造关卡 `0x4671e1` 经 GOT `0x9baee0` 调用此函数；arm64 `send_buffer`
//!   `0x3d793c` 的直接调用也来自 `generate_level_custom +0x424`。
//!
//! ## 函数清单（arm64 符号，`观测`）
//!
//! Android 的独立符号有 `add_event`、`send_buffer`。该表中未见 `new`、`tick`、
//! 没有 `subscribe_to_events_event_handler` —— 与"manager"的形态（`new` +
//! `subscribe_to_events_event_handler` + `send_all_info_events`）**完全不同**，
//! 这是它不在注册表里的结构性原因。

use std::collections::VecDeque;

use crate::events::Event;
use crate::graphwar_event::GraphwarEvent;

/// 出站事件缓冲。
///
/// 原版 `GraphwarEventQueue`（Windows 符号 `add_event` / `get_event` / `send_buffer` /
/// `clear_buffer`）内部由主队列 `VecDeque<GraphwarEvent>`、暂存缓冲 `Vec<GraphwarEvent>` 与
/// `buffering: bool` 组成。探针可用 [`Self::drain_tags`] 读取主队列的判别值。
#[repr(C)]
#[derive(Debug, Default)]
pub struct GraphwarEventQueue {
    queue: VecDeque<GraphwarEvent>,
    staged: Vec<GraphwarEvent>,
    buffering: bool,
}

impl GraphwarEventQueue {
    pub fn new() -> Self {
        Self {
            queue: VecDeque::new(),
            staged: Vec::new(),
            buffering: false,
        }
    }

    /// Linux 0x3d3530。两条分支都移动同一个 72 字节的事件。
    pub fn add_event(&mut self, event: GraphwarEvent) {
        if self.buffering {
            self.staged.push(event);
        } else {
            self.queue.push_back(event);
        }
    }

    /// 切换是否暂存到 `staged` 缓冲（对应原版 `buffering` 标志位）。
    pub fn set_buffering(&mut self, buffering: bool) {
        self.buffering = buffering;
    }

    pub fn is_buffering(&self) -> bool {
        self.buffering
    }

    /// Linux 0x3d3410。按暂存顺序克隆到主队尾，然后释放暂存事件，保留容量与开关。
    pub fn send_buffer(&mut self) {
        for entry in &self.staged {
            self.queue.push_back(entry.clone());
        }
        self.clear_buffer();
    }

    /// 清空暂存缓冲（对应原版 `GraphwarEventQueue::clear_buffer`）。
    pub fn clear_buffer(&mut self) {
        self.staged.clear();
    }

    /// 暂存缓冲当前条数。
    pub fn staged_len(&self) -> usize {
        self.staged.len()
    }

    /// Windows 具名 get_event，Linux 0x3d3630 的处理循环只取主队首。
    pub fn get_event(&mut self) -> Option<GraphwarEvent> {
        self.queue.pop_front()
    }

    /// 整批取走所有条目（保留完整载荷与 FIFO 顺序）。
    pub fn drain_entries(&mut self) -> Vec<GraphwarEvent> {
        self.queue.drain(..).collect()
    }

    /// 离线观测只在出队后投影为判别值。
    pub fn drain_tags(&mut self) -> Vec<Event> {
        self.queue.drain(..).map(|entry| entry.event()).collect()
    }

    /// 清空主队列与暂存缓冲。
    pub fn clear(&mut self) {
        self.queue.clear();
        self.staged.clear();
    }

    /// 主队列中的事件总数。
    pub fn len(&self) -> usize {
        self.queue.len()
    }

    pub fn is_empty(&self) -> bool {
        self.queue.is_empty()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::graphwar_event as ge;

    #[test]
    fn queue_layout_and_buffering_flag_match_linux() {
        use std::mem::{offset_of, size_of};

        assert_eq!(size_of::<GraphwarEvent>(), 0x48);
        assert_eq!(size_of::<Option<GraphwarEvent>>(), 0x48);
        assert_eq!(size_of::<GraphwarEventQueue>(), 64);
        assert_eq!(offset_of!(GraphwarEventQueue, queue), 0);
        assert_eq!(offset_of!(GraphwarEventQueue, staged), 0x20);
        assert_eq!(offset_of!(GraphwarEventQueue, buffering), 0x38);
    }

    #[test]
    fn payload_events_round_trip_in_fifo_order() {
        let mut q = GraphwarEventQueue::new();
        q.add_event(GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id: 228 }));
        q.add_event(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 230 }));
        q.add_event(GraphwarEvent::ChatMessage(ge::ChatMessageEvent {
            entity_id: 229,
            message: "glhf".to_string(),
        }));

        assert_eq!(q.len(), 3);
        assert_eq!(
            q.get_event(),
            Some(GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id: 228 }))
        );
        assert_eq!(
            q.drain_entries(),
            vec![
                GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 230 }),
                GraphwarEvent::ChatMessage(ge::ChatMessageEvent {
                    entity_id: 229,
                    message: "glhf".to_string(),
                }),
            ]
        );
        assert!(q.is_empty());
    }

    #[test]
    fn buffering_stages_until_flush_or_clear() {
        let mut q = GraphwarEventQueue::new();
        q.set_buffering(true);
        q.add_event(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 9 }));
        assert!(q.is_empty());
        assert_eq!(q.staged_len(), 1);

        q.clear_buffer();
        assert_eq!(q.staged_len(), 0);

        q.add_event(GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id: 12 }));
        q.send_buffer();
        assert_eq!(q.staged_len(), 0);
        assert_eq!(q.len(), 1);
        assert_eq!(
            q.get_event(),
            Some(GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id: 12 }))
        );
    }

    #[test]
    fn c2s_events_keep_tags_and_fields() {
        let mut q = GraphwarEventQueue::new();
        let ev_conn = GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 11 });
        let ev_drop_reason = GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
            connection_id: 12,
            reason: Some("Incompatible version".to_string()),
        });
        let ev_drop_none = GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
            connection_id: 13,
            reason: None,
        });
        let ev_bot = GraphwarEvent::BotAdded(ge::BotAddedEvent {
            connection_id: 11,
            player_id: 201,
            level: 4,
        });

        assert_eq!(ev_conn.event(), Event::NewConnection);
        assert_eq!(ev_conn.wire_tag(), 5);
        assert_eq!(ev_drop_reason.event(), Event::ConnectionRemoved);
        assert_eq!(ev_drop_reason.wire_tag(), 6);
        assert_eq!(ev_drop_none.event(), Event::ConnectionRemoved);
        assert_eq!(ev_bot.event(), Event::BotAdded);
        assert_eq!(ev_bot.wire_tag(), 10);

        q.add_event(ev_conn.clone());
        q.add_event(ev_drop_reason.clone());
        q.add_event(ev_drop_none.clone());
        q.add_event(ev_bot.clone());
        assert_eq!(q.len(), 4);
        assert_eq!(
            q.drain_entries(),
            vec![ev_conn.clone(), ev_drop_reason.clone(), ev_drop_none.clone(), ev_bot.clone()]
        );

        q.add_event(ev_conn);
        q.add_event(ev_drop_none);
        q.add_event(ev_bot);
        assert_eq!(
            q.drain_tags(),
            vec![Event::NewConnection, Event::ConnectionRemoved, Event::BotAdded]
        );
        assert!(q.is_empty());
    }
}
