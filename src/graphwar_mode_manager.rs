//! 原版 `src/graphwar_mode_manager.rs` —— **三套"模式"的持有者**。
//!
//! ## 一句话结论（2026-11-07，`docs/16-client.md` §30.4）
//!
//! `GraphwarModeManager` 拿的是 **`AxisMode` / `FunctionMode` / `TimeMode` 三套**，
//! **`TurnMode` 不在这个模块里** —— 它在 `graphwar_turn_manager`
//! （arm64 符号 `graphwar_turn_manager::GraphwarTurnManager::set_turn_mode`；
//! 它的 `TurnMode` 序列化臂在 x86 目标 `0x479310`，`docs/07` §5.3.3）。
//! 所以「四套模式一个主人」是**错的**：
//! 3 + 1 两个主人，`docs/16-client.md` §16 那张"四格模式"表指的是**界面上的四个按钮**，
//! 不是同一个 Rust 结构体。
//!
//! ## 谁写它（arm64 2.0.60 符号表 + `bl` 图，`观测`）
//!
//! | 方法 | 唯一的直接调用者 |
//! |---|---|
//! | `set_axis_mode` | `GraphwarRemoteEventHandler::handle_server_remote_event` |
//! | `set_function_mode` | `GraphwarRemoteEventHandler::handle_server_remote_event` |
//! | `set_time_mode` | `GraphwarLevelManager::setup_level`、`GraphwarRemoteEventHandler::handle_server_remote_event` |
//!
//! 三个 setter 的**函数体是同一个形状**（各 124 字节）：
//! `borrow_mut → 写 1 个字节 → GraphwarEventQueue::add_event ×1`。
//! 也就是说 setter **只负责落值和广播**，没有任何校验、没有 `TurnMode`、没有"重算"。
//!
//! ## 它是不是"当前模式的唯一真相"？——**不是**
//!
//! 三条否证（都是 `观测`）：
//!
//! 1. **写入者是"服务器遥控"**：`handle_server_remote_event` 是**收到服务器事件**才写，
//!    客户端的 UI 按钮不直接写这里——它走
//!    `GraphwarGameStateManager::request_{axis,function,turn,time}_mode_change`
//!    → 发 `AxisModeChangeRequest`(18)/`FunctionModeChangeRequest`(19)/
//!    `TurnModeChangeRequest`(20)/`TimeModeChangeRequest`(21)（`docs/07` §4）→
//!    **服务器**回 `AxisModeInfo`(45) 等才落值。所以权威在服务器，本模块是**副本**。
//! 2. **同一个值还有第二个副本**：`GraphwarSetupControl` 的按钮图标
//!    （`AxisModeButton`/`TimeModeButton` …）由 `GraphwarTextureLoader::get_time_mode_texture`
//!    按模式挑 `res://turn_30s.svg` 这一类贴图（`docs/16-client.md` §28）。
//! 3. **第 4 套模式在主人在别处**，见上。
//!
//! ## 原版函数清单（arm64 符号，`观测`）
//!
//! `GraphwarModeManager`: `new`、`set_axis_mode`、`set_function_mode`、`set_time_mode`、
//! `send_all_info_events`、`subscribe_to_events_event_handler`（只有 `{{closure}}`）。
//! 另有 `AxisMode`/`FunctionMode`/`TimeMode` 的 serde `serialize`/`deserialize`
//! （枚举变体取值见 `docs/07` §5.2，**本模块不重抄**）。
//!
//! 注意 `0x4b07a0` 上**三个** `__FieldVisitor::expecting` 是同一地址（`14` 字节的
//! 同一个函数体）——链接器把三个枚举的同形小函数合并了，别误读成"只有一个枚举"。

use crate::events::Event;
use crate::graphwar_event_handler::GraphwarEventHandler;
use crate::graphwar_event_queue::{GraphwarEventQueue, QueuedEvent};
use crate::graphwar_module_container::GraphwarModuleContainer;
use crate::weak_caller::WeakCaller;
use std::cell::RefCell;
use std::rc::{Rc, Weak};

/// `axis_mode`（`docs/07` §5.2，判别值 = 声明顺序，`逐位`）。
///
/// 语义：坐标轴网格画多密。`OnlyMain` 只画主轴，`EveryUnit` 每格都画。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, serde::Serialize, serde::Deserialize)]
#[repr(u8)]
pub enum AxisMode {
    #[default]
    NoAxis = 0,
    OnlyMain = 1,
    EveryFive = 2,
    EveryUnit = 3,
}

/// `function_mode`（`docs/07` §5.2，`逐位`）。2 个变体。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, serde::Serialize, serde::Deserialize)]
#[repr(u8)]
pub enum FunctionMode {
    #[default]
    NormalFunction = 0,
    DiffEqFunction = 1,
}

/// `time_mode`（`docs/07` §5.2，`逐位`）。6 个变体，**按秒数升序**，最后一个是无限。
///
/// # 唯一定义（T78 收敛，`docs/06-verification.md` (6-120)）
///
/// 本轮之前这个枚举有**两份定义**：这里 + `graphwar_setup_control.rs` 里一份
/// （那份**没有** `#[repr(u8)]`，且多 `PartialOrd/Ord/Hash`）。原版只有一个
/// `enum TimeMode`（单态 `0x3cbce0`、跳表 `0x1c6350`），所以本轮把
/// `graphwar_setup_control` 那份**定义删掉**、改成 `pub use` 指到这里，
/// 两份的 derive 集合取**并集**（`PartialOrd/Ord/Hash` 从被删的那份接过来）。
///
/// 界面/循环那一侧的固有项（`ALL`/`from_u8`/`as_u8`/`name`/`icon_path`/
/// `duration_secs`/`initial_timer_secs`/`timer_label`/`next`/`prev`/`from_level_byte`）
/// 仍写在 `graphwar_setup_control.rs` 的 `impl TimeMode` 里 —— 同一个 crate 内给
/// 别处定义的类型写 inherent impl 是合法的，而且那些项的证据（图标表 `0x4c9190`、
/// 名字表 `.data.rel.ro`）属于界面侧。**`ALL` 只在界面侧存在一处**。
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Default, serde::Serialize, serde::Deserialize)]
#[repr(u8)]
pub enum TimeMode {
    #[default]
    Timer30s = 0,
    Timer1m = 1,
    Timer2m = 2,
    Timer3m = 3,
    Timer5m = 4,
    TimerInf = 5,
}

impl TimeMode {
    /// 每回合的秒数；`TimerInf` 没有时限（原版 `turn_inf.svg`，无倒计时）。
    ///
    /// 这是**数据层真值**；界面侧的 [`graphwar_setup_control::TimeMode::duration_secs`]
    /// 转调本函数（T78 收敛前它是第二份手写 `match`，见 `docs/06-verification.md` (6-120)）。
    pub const fn seconds(self) -> Option<u32> {
        match self {
            TimeMode::Timer30s => Some(30),
            TimeMode::Timer1m => Some(60),
            TimeMode::Timer2m => Some(120),
            TimeMode::Timer3m => Some(180),
            TimeMode::Timer5m => Some(300),
            TimeMode::TimerInf => None,
        }
    }

    /// 界面上那张图标的资源名（`docs/16-client.md` §28 的 `.rodata` 实测值）。
    ///
    /// 界面侧 [`graphwar_setup_control::TimeMode::icon_path`] 转调本函数；那张
    /// `.rodata` 表 `TIME_MODE_ICONS` 仍留在 `graphwar_setup_control`，并由单测
    /// `time_mode_icon_table_matches_the_canonical_impl` **逐项交叉校验**（T78）。
    pub const fn icon(self) -> &'static str {
        match self {
            TimeMode::Timer30s => "res://turn_30s.svg",
            TimeMode::Timer1m => "res://turn_1m.svg",
            TimeMode::Timer2m => "res://turn_2m.svg",
            TimeMode::Timer3m => "res://turn_3m.svg",
            TimeMode::Timer5m => "res://turn_5m.svg",
            TimeMode::TimerInf => "res://turn_inf.svg",
        }
    }

    /// 协议里用的名字（serde 外部表示的变体名）。
    ///
    /// 界面侧 [`graphwar_setup_control::TimeMode::name`] 转调本函数；名字表
    /// `MODE_NAME_TABLE` 仍留在 `graphwar_setup_control`，由单测
    /// `time_mode_name_table_matches_the_canonical_impl` 逐项交叉校验（T78）。
    ///
    /// **逐位**：单态 `0x3cbce0` 的 `Serialize` 体里是跳表 `0x1c6350`（6 项），每个 case
    /// 一条 `lea r?,[rip+变体名]` + `mov r32,LEN`（LEN 自校验）⇒ 线上写的就是变体名字面量。
    /// 见 `fixtures/struct_audit_plan2.txt` §1 E6 与 `docs/06-verification.md` (6-109.4)。
    pub const fn as_str(self) -> &'static str {
        match self {
            TimeMode::Timer30s => "Timer30s",
            TimeMode::Timer1m => "Timer1m",
            TimeMode::Timer2m => "Timer2m",
            TimeMode::Timer3m => "Timer3m",
            TimeMode::Timer5m => "Timer5m",
            TimeMode::TimerInf => "TimerInf",
        }
    }

    /// 从协议名解析（反方向 = serde 的 `visit_str` 逐名字比较；未知名字返回 `None`，
    /// 与 serde 的「未知变体 ⇒ 反序列化失败」一致）。
    pub fn from_str(s: &str) -> Option<Self> {
        Some(match s {
            "Timer30s" => TimeMode::Timer30s,
            "Timer1m" => TimeMode::Timer1m,
            "Timer2m" => TimeMode::Timer2m,
            "Timer3m" => TimeMode::Timer3m,
            "Timer5m" => TimeMode::Timer5m,
            "TimerInf" => TimeMode::TimerInf,
            _ => return None,
        })
    }
}

/// **协议名**（serde 外部表示）的两个方向：`serialize_str(变体名)` / `visit_str` 逐字节比较。
///
/// **逐位**：单态 `0x3cb560` 的 `Serialize` 体里是跳表 `0x1be124`（4 项），每个 case
/// 一条 `lea r?,[rip+变体名]` + `mov r32,LEN`（LEN 自校验）；变体名与判别值见
/// `fixtures/struct_audit2.tsv` 的 `AxisMode` 行（`docs/06-verification.md` (6-109.4)）。
impl AxisMode {
    /// 协议里用的名字。
    pub fn as_str(self) -> &'static str {
        match self {
            AxisMode::NoAxis => "NoAxis",
            AxisMode::OnlyMain => "OnlyMain",
            AxisMode::EveryFive => "EveryFive",
            AxisMode::EveryUnit => "EveryUnit",
        }
    }

    /// 从协议名解析（未知名字 ⇒ `None`）。
    pub fn from_str(s: &str) -> Option<Self> {
        Some(match s {
            "NoAxis" => AxisMode::NoAxis,
            "OnlyMain" => AxisMode::OnlyMain,
            "EveryFive" => AxisMode::EveryFive,
            "EveryUnit" => AxisMode::EveryUnit,
            _ => return None,
        })
    }
}

/// **协议名**（serde 外部表示）的两个方向，见 [`AxisMode`] 的同一段说明。
///
/// **逐位**：单态 `0x3cb670` 没有跳表（2 变体走 `cmp byte,0` + `cmovne`），
/// 两个变体名都在 `.rodata` 里、由 `Serialize` 的两条 `lea` 取用（`docs/06-verification.md` (6-109.4)）。
impl FunctionMode {
    /// 协议里用的名字。
    pub fn as_str(self) -> &'static str {
        match self {
            FunctionMode::NormalFunction => "NormalFunction",
            FunctionMode::DiffEqFunction => "DiffEqFunction",
        }
    }

    /// 从协议名解析（未知名字 ⇒ `None`）。
    pub fn from_str(s: &str) -> Option<Self> {
        Some(match s {
            "NormalFunction" => FunctionMode::NormalFunction,
            "DiffEqFunction" => FunctionMode::DiffEqFunction,
            _ => return None,
        })
    }
}

/// 三个模式的**同一个**持有者。
///
/// `TurnMode` 故意**不在这里**（见模块文档）。加进来会与
/// `graphwar_turn_manager` 形成两个真相，而机器码里没有第二个副本。
///
/// # 事件流（任务 40 补，`wired` 的第二件）
///
/// `new`（x86 `0x5186c0`）**只订阅 1 条**（`观测`）：
///
/// ```text
/// 0x518753  lea rsi,'new_connection_event' / 0x518761 mov edx,0x14
/// 0x51875a  lea r8, slot 0x9626c8 (+0x20 = 0x9626e8 → 跳板 0x5186a0 → 0x5185a0 send_all_info_events)
/// 0x51876c  call [slot 0x9bac88] -> 0x3d38f0          ; subscribe_to_event
/// ```
///
/// ⚠️ 这与 `docs/16` §41 的"15 号槽 `assembled`"相比**多一条新事实**：
/// 该模块订阅的是 `new_connection_event`（不是四个 `*_mode_change_request`），
/// 也就是说"收到新连接就把三个模式重播一遍"，**不**从服务器遥控里订阅模式变更。
///
/// `new` 同时给出 32 字节布局（`观测`，`0x5186ff`–`0x51870b`，管理体基址 = `rax+0x18`）：
/// `+0x00` 弱自句柄 / `+0x08` 事件队列 `Rc` / `+0x10` 容器 `Weak` /
/// `+0x18` `word 0x0301`（= 两个模式字节 `0x01/0x03`，第三个 `+0x1a = 0`）。
/// Linux 0x51870b 的初值顺序为 Timer1m、EveryUnit、NormalFunction。
///
/// 发方向 3 条（`观测`，arm64 `0x497dc8` / `0x497ec0` / `0x497e44` + `0x497f3c`）：
/// `AxisModeInfo`(45) / `FunctionModeInfo`(46) / `TimeModeInfo`(48)。
#[repr(C)]
#[derive(Default)]
pub struct GraphwarModeManager {
    pub self_weak: Weak<RefCell<Self>>,
    pub event_queue: Rc<RefCell<GraphwarEventQueue>>,
    pub container: Weak<RefCell<GraphwarModuleContainer>>,
    pub time_mode: TimeMode,
    pub axis_mode: AxisMode,
    pub function_mode: FunctionMode,
}

const _: () = {
    assert!(std::mem::size_of::<GraphwarModeManager>() == 32);
    assert!(std::mem::offset_of!(GraphwarModeManager, time_mode) == 0x18);
    assert!(std::mem::offset_of!(GraphwarModeManager, axis_mode) == 0x19);
    assert!(std::mem::offset_of!(GraphwarModeManager, function_mode) == 0x1a);
};

/// `new` 订阅的那一条（`0x518753` 的 `lea rsi` + `mov edx, 0x14`）。
pub const SUBSCRIBED_EVENTS: [&str; 1] = ["new_connection_event"];

/// `send_all_info_events` 一次吐哪三个事件（判别值取自 `docs/07` §4）。
///
/// 顺序照 `GraphwarModeManager::send_all_info_events` 的函数体
/// （arm64 `0x497f3c`，296 字节，3 条 `add_event`）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ModeInfoEvent {
    /// 判别值 45，字段 `axis_mode`
    AxisModeInfo(AxisMode),
    /// 判别值 46，字段 `function_mode`
    FunctionModeInfo(FunctionMode),
    /// 判别值 48，字段 `time_mode`
    TimeModeInfo(TimeMode),
}

impl ModeInfoEvent {
    /// 这条事件在发件箱里对应的判别值（`docs/07` §3.3 的 45 / 46 / 48）。
    pub const fn event(self) -> Event {
        match self {
            ModeInfoEvent::AxisModeInfo(_) => Event::AxisModeInfo,
            ModeInfoEvent::FunctionModeInfo(_) => Event::FunctionModeInfo,
            ModeInfoEvent::TimeModeInfo(_) => Event::TimeModeInfo,
        }
    }
}

/// `[ModeInfoEvent; 3]` 的别名。
///
/// ⚠️ **不是为了好看，是为了修掉一个扫描器假阴性**（T111 发现并登记）：
/// `tools/function_coverage.py::scan_file` 判"函数有没有函数体"用的是
/// `has_body = (nsc < 0) or (nob < nsc)` —— 它取函数名之后的**第一个 `{`** 与
/// **第一个 `;`** 比先后。返回类型写成数组 `[T; 3]` 时，那个 `;` 在 `{` 之前 ⇒
/// 这个函数被**误判成"只有声明没有体"**（`FnDef.has_body = False`），于是
/// `function_coverage.tsv` 把它判成 `F3 / register-only`，
/// 尽管函数体就在 `src/graphwar_mode_manager.rs` 里。
/// 用一层类型别名把 `;` 挪出签名后，扫描器能看见函数体。
/// **这不是新增复原**：函数体一个字都没动，只是让机判能看见它（见 `docs/06-verification.md` (6-157.6)）。
pub type ModeInfoEvents = [ModeInfoEvent; 3];

impl GraphwarModeManager {
    /// Linux 0x5186c0，经 0x9bbcf0 在 0x4512b6、0x517d36 各构造一次。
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
                time_mode: TimeMode::Timer1m,
                axis_mode: AxisMode::EveryUnit,
                function_mode: FunctionMode::NormalFunction,
            })
        });
        manager.borrow_mut().subscribe_to_events_event_handler(handler);
        manager
    }

    fn subscribe_to_events_event_handler(&mut self, handler: &mut GraphwarEventHandler) {
        let caller = WeakCaller::new(self.self_weak.clone());
        assert!(
            handler.subscribe_to_payload(SUBSCRIBED_EVENTS[0], move |_| {
                caller.clone().call_0(|manager| {
                    manager.send_all_info_events();
                });
            })
        );
    }

    /// 独立测试用的模式快照，与实机的共享队列隔离。
    pub fn with_modes(
        axis_mode: AxisMode,
        function_mode: FunctionMode,
        time_mode: TimeMode,
    ) -> Self {
        Self {
            axis_mode,
            function_mode,
            time_mode,
            ..Self::default()
        }
    }

    fn publish(&self, event: ModeInfoEvent) -> ModeInfoEvent {
        self.event_queue.borrow_mut().add_event(match event {
            ModeInfoEvent::AxisModeInfo(mode) => QueuedEvent::AxisModeInfo {
                axis_mode: mode,
            },
            ModeInfoEvent::FunctionModeInfo(mode) => QueuedEvent::FunctionModeInfo {
                function_mode: mode,
            },
            ModeInfoEvent::TimeModeInfo(mode) => QueuedEvent::TimeModeInfo {
                time_mode: mode,
            },
        });
        event
    }

    pub fn set_axis_mode(&mut self, mode: AxisMode) -> ModeInfoEvent {
        self.axis_mode = mode;
        self.publish(ModeInfoEvent::AxisModeInfo(mode))
    }

    pub fn set_function_mode(&mut self, mode: FunctionMode) -> ModeInfoEvent {
        self.function_mode = mode;
        self.publish(ModeInfoEvent::FunctionModeInfo(mode))
    }

    /// Linux 0x518530，0x49be4d 经 0x9bbfc8 调用。+0x18 写入后在 0x518569 发 48。
    /// arm64 0x497e44 具有相同 Location :113，见 tools/turn_manager_oracle.py。
    pub fn set_time_mode(&mut self, mode: TimeMode) -> ModeInfoEvent {
        self.time_mode = mode;
        self.publish(ModeInfoEvent::TimeModeInfo(mode))
    }

    pub const fn get_axis_mode(&self) -> AxisMode {
        self.axis_mode
    }

    /// 读取当前函数模式（对应原版 `FunctionPoints` 等路径读取的 `function_mode` 字节）。
    pub const fn get_function_mode(&self) -> FunctionMode {
        self.function_mode
    }

    /// 读取当前时间模式（对应原版结构体中的 `time_mode` 字节）。
    pub const fn get_time_mode(&self) -> TimeMode {
        self.time_mode
    }

    /// 对应 `0x497f3c`：三个事件按 `45 / 46 / 48` 顺序全量广播。
    pub fn send_all_info_events(&self) -> ModeInfoEvents {
        [
            self.publish(ModeInfoEvent::AxisModeInfo(self.axis_mode)),
            self.publish(ModeInfoEvent::FunctionModeInfo(self.function_mode)),
            self.publish(ModeInfoEvent::TimeModeInfo(self.time_mode)),
        ]
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 订阅方向：`new`（`0x5186c0`）只订一条 `new_connection_event`。
    #[test]
    fn new_registers_the_single_observed_subscription() {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::with_queue(queue.clone());
        let m = GraphwarModeManager::new(&mut handler, queue.clone(), Weak::new());
        assert_eq!(handler.subscriber_count("new_connection_event"), 1);
        assert!(queue.borrow().is_empty());
        assert_eq!(m.borrow().time_mode, TimeMode::Timer1m);
        assert_eq!(m.borrow().axis_mode, AxisMode::EveryUnit);
        assert_eq!(m.borrow().function_mode, FunctionMode::NormalFunction);
        for name in [
            "axis_mode_info_event",
            "function_mode_info_event",
            "time_mode_info_event",
        ] {
            assert!(handler.subscribe_to_event(name));
        }

        queue
            .borrow_mut()
            .add_event(QueuedEvent::NewConnection { connection_id: 8 });
        assert_eq!(
            handler.process_events(),
            [
                Event::NewConnection,
                Event::AxisModeInfo,
                Event::FunctionModeInfo,
                Event::TimeModeInfo
            ]
        );
        drop(m);
        queue
            .borrow_mut()
            .add_event(QueuedEvent::NewConnection { connection_id: 9 });
        assert_eq!(handler.process_events(), [Event::NewConnection]);
    }

    #[test]
    fn setters_write_back_and_emit() {
        let mut m = GraphwarModeManager::default();
        m.set_axis_mode(AxisMode::EveryFive);
        assert_eq!(m.axis_mode, AxisMode::EveryFive);
        assert_eq!(m.event_queue.borrow().len(), 1);
        m.set_function_mode(FunctionMode::DiffEqFunction);
        assert_eq!(m.function_mode, FunctionMode::DiffEqFunction);
        assert_eq!(m.event_queue.borrow().len(), 2);
        m.set_time_mode(TimeMode::Timer3m);
        assert_eq!(m.time_mode, TimeMode::Timer3m);
        assert_eq!(m.event_queue.borrow().len(), 3);
        // 判别值与 `docs/07` §3.3 全表的 45 / 46 / 48 一致
        assert_eq!(
            (
                Event::AxisModeInfo.wire_tag(),
                Event::FunctionModeInfo.wire_tag(),
                Event::TimeModeInfo.wire_tag()
            ),
            (45, 46, 48)
        );
        assert_eq!(
            m.event_queue.borrow_mut().drain_tags(),
            [
                Event::AxisModeInfo,
                Event::FunctionModeInfo,
                Event::TimeModeInfo
            ]
        );
        assert_eq!(m.event_queue.borrow().len(), 0);
    }

    /// `new_connection_event` 的处理 = 三个模式全量重播（跳板 `0x5186a0` → `0x5185a0`）。
    #[test]
    fn new_connection_replays_three_modes() {
        let m = GraphwarModeManager::with_modes(
            AxisMode::OnlyMain,
            FunctionMode::NormalFunction,
            TimeMode::TimerInf,
        );
        let replayed = m.send_all_info_events();
        assert_eq!(replayed.len(), 3);
        assert_eq!(replayed[0], ModeInfoEvent::AxisModeInfo(AxisMode::OnlyMain));
        assert_eq!(
            replayed[1],
            ModeInfoEvent::FunctionModeInfo(FunctionMode::NormalFunction)
        );
        assert_eq!(replayed[2], ModeInfoEvent::TimeModeInfo(TimeMode::TimerInf));
        assert_eq!(m.event_queue.borrow().len(), 3, "重播也要进发件箱");
        assert_eq!(m.axis_mode, AxisMode::OnlyMain, "重播不改表");
    }
}
