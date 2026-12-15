//! 回放界面控制器：`GraphwarReplayScreenControl` —— **点「回放」进的那一屏**。
//!
//! 证据分级沿用仓库约定：**逐位** / **观测** / **推断** / **未知**。
//! 地址一律写 **vaddr**（Ghidra = vaddr + `0x100000`）。
//!
//! ## 0. 回放列表控制流（观测，Linux、Windows、Android 2.0.60）
//!
//! 本模块早期曾推断「`update_replay_list` 是后台线程解析、`process` 按 60 tick/s 推进播放游标」。
//! 三平台反汇编显示以下调用顺序。
//!
//! 1. **没有后台线程**：回放目录扫描与单份解析全部在**主线程**完成——`update` 把目录文件名
//!    按**逆序**塞进 `pending_replays: VecDeque<String>`，`process` 每帧只 `pop_front()` **1 份**
//!    做主线程分帧加载；
//! 2. **没有播放时钟/游标**：回放播放属于 `GraphwarReplayPlayer`（`src/graphwar_replay_player.rs`）。
//!    本模块的通道只用于点击 `PlayReplayButton` 后把选中的 `Vec<EventInfo>` 发送给 `GraphwarRootNode`；
//! 3. **`update_replay_list::{{closure}}` 是 `PlayReplayButton` 的点击回调**（不是后台线程体）：
//!    每次点击时新建 `GraphwarReplayReader`、调用 `load_games()` + `load_game(file_name)`，再通过
//!    `mpmc::Sender<Vec<EventInfo>>::send` 送回根节点。
//!
//! ## 1. 入口清单（4 个，按控制流标注）
//!
//! | 函数 | arm64 vaddr / 字节 | x86 vaddr / 字节 | 职责 | 等级 |
//! |---|---|---|---|---|
//! | `new` | `0x4cadfc` / 240 | `0x4c6b40` / 373 + `Rc::new_cyclic_in` | 建 `mpmc` 通道、找 `ReplaysContainer`、返回 `(Rc<RefCell<Self>>, Receiver)` | 观测 |
//! | `update` | `0x4caeec` / 588 | `0x4c6cc0` | 对旧行 `queue_free` 并清空 `entries` → `load_games()` → 清空并**逆序**压入 `pending_replays` | 观测 |
//! | `update_replay_list::{{closure}}` | `0x4cac88` / 372 | `0x4c69a0` | `PlayReplayButton` 回调：重读该回放并 `send(Vec<EventInfo>)` | 观测 |
//! | `process` | `0x4cb138` / 6760 | `0x4c6f40` / 8779 | 主线程每帧弹 1 份回放 → 解析时间戳与 6 类元数据事件 → 建行并填 UI | 观测 |
//!
//! ## 2. 发布版结构体布局（观测，`RcInner = 0xb8`，结构体本体 = `0xa0`）
//!
//! ```text
//! +0x00 (16 B)  replay_tx: mpmc::Sender<Vec<EventInfo>>
//! +0x10 (24 B)  replay_reader: GraphwarReplayReader
//! +0x28 (32 B)  pending_replays: VecDeque<String>   ; cap@+0x28, ptr@+0x30, head@+0x38, len@+0x40
//! +0x48 ( 8 B)  self_weak: Weak<RefCell<Self>>
//! +0x50 (48 B)  entries: HashMap<String, Gd<Node>>  ; 桶步长 0x28 = String(24) + Gd(16)
//! +0x80 (16 B)  root_node: Gd<Node>
//! +0x90 (16 B)  replays_container: Gd<VBoxContainer>
//! ```
//!
//! ## 3. `ReplayEntryInfo`（0x4c7023..0x4c7083，位于栈 +0x90，0x58 字节）
//!
//! 1. `let Some(file_name) = self.pending_replays.pop_front() else { return; };`（每帧最多 1 份）；
//! 2. 初始化默认值：`axis_mode = EveryUnit(3)`、`function_mode = NormalFunction(0)`、
//!    `turn_mode = SequentialTurns(0)`、`time_mode = Timer1m(1)`、`turn_limit = None`、
//!    `replay_name = ""`、`game_name = ""`；
//! 3. 调用 `replay_reader.load_game(file_name)` 得 `Vec<EventInfo>`；
//! 4. 把 `file_name` 按 `i64` Unix 秒解析并格式化为 UTC `"%Y-%m-%d %H:%M:%S"` 写入 `replay_name`；
//!    解析失败或越界时**保持空串 `""`**（不回退文件名，也不中止加载）；
//! 5. 顺序扫描全部事件（同类事件后到覆盖先到）：`GameNameInfo`(29)、`AxisModeInfo`(45)、
//!    `FunctionModeInfo`(46)、`TurnModeInfo`(47)、`TimeModeInfo`(48)、`TurnLimitInfo`(57)；
//! 6. 两条跳过守卫：若 `game_name.is_empty()` 或 `entries.contains_key(&file_name)`，直接返回不建行；
//! 7. 加载 `res://replay_entry.tscn` → `instantiate_as()` → `ReplaysContainer.add_child()` →
//!    给 `PlayReplayButton` 挂点击回调 → 插入 `entries` → 依次写 `ReplayName`、`GameName`、
//!    `AxisModeButton`、`FunctionModeButton`、`TurnModeButton`；
//! 8. `TimeModeButton` 规则：先查 `button.get_text() == ""`，为空才写 `time_mode` 图标；
//!    随后若 `turn_limit == Some(n)`，则先 `call("set_button_icon", &[Variant::nil()])` 清空图标，
//!    再 `set_text(&n.to_string())`。

use std::cell::RefCell;
use std::rc::{Rc, Weak};
use std::collections::{HashMap, VecDeque};
use crate::graphwar_replay_reader::GraphwarReplayReader;
use std::sync::mpsc::{self, Receiver, Sender};

use crate::graphwar_game_recorder::EventInfo;
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use crate::graphwar_turn_manager::TurnMode;

/// 四个模式按钮的控件名（`.rodata` 相邻字面量，逐位）。
pub const MODE_BUTTONS: [&str; 4] = [
    "AxisModeButton",
    "FunctionModeButton",
    "TurnModeButton",
    "TimeModeButton",
];

/// 条目场景路径（逐位）。
pub const ENTRY_SCENE: &str = "res://replay_entry.tscn";

/// 条目里放格式化 UTC 时间戳的标签名（逐位）。
pub const ENTRY_NAME_LABEL: &str = "ReplayName";

/// 条目里放对局名的标签名（逐位）。
pub const ENTRY_GAME_NAME_LABEL: &str = "GameName";

/// 条目里的播放回放按钮名（逐位）。
pub const PLAY_REPLAY_BUTTON: &str = "PlayReplayButton";

/// 回放列表容器节点名（`new` 中用递归查找定位，逐位）。
pub const REPLAYS_CONTAINER: &str = "ReplaysContainer";

/// 清空/设置图标的方法名（`TurnLimitInfo` 用 `Object::call("set_button_icon", &[Variant::nil()])`，逐位）。
pub const SET_BUTTON_ICON: &str = "set_button_icon";

/// 回放文件名 Unix 秒转换成的 UTC 时间格式（长度 17，逐位）。
pub const TIMESTAMP_FORMAT: &str = "%Y-%m-%d %H:%M:%S";

/// 原版 `GraphwarReplayScreenControl` 结构体大小（逐位）。
pub const STRUCT_SIZE: usize = 0xa0;

/// 原版 `RcInner<RefCell<GraphwarReplayScreenControl>>` 分配大小（逐位）。
pub const RC_INNER_SIZE: usize = 0xb8;

/// 原版 `ReplayEntryInfo` 结构体大小（逐位）。
pub const ENTRY_INFO_SIZE: usize = 0x58;

/// `ReplayEntryInfo` 初始默认 `AxisMode`（`EveryUnit = 3`，逐位）。
pub const DEFAULT_AXIS_MODE: AxisMode = AxisMode::EveryUnit;

/// `ReplayEntryInfo` 初始默认 `FunctionMode`（`NormalFunction = 0`，逐位）。
pub const DEFAULT_FUNCTION_MODE: FunctionMode = FunctionMode::NormalFunction;

/// `ReplayEntryInfo` 初始默认 `TurnMode`（`SequentialTurns = 0`，逐位）。
pub const DEFAULT_TURN_MODE: TurnMode = TurnMode::SequentialTurns;

/// `ReplayEntryInfo` 初始默认 `TimeMode`（`Timer1m = 1`，逐位）。
pub const DEFAULT_TIME_MODE: TimeMode = TimeMode::Timer1m;

/// `load_game` 的返回类型别名：一局的全部事件（replay 文件 = gzip JSONL）。
pub type LoadedGame = Vec<EventInfo>;

pub use crate::_scaffold::replay_screen::{
    ReplayFiles, ReplayProcessStep, ReplayRowId, ReplayScreenHost,
};

/// 一个回放条目的完整元数据（原版 `ReplayEntryInfo`，8 个字段，**逐位**）。
#[derive(Debug, Clone, PartialEq, Eq)]
#[repr(C)]
pub struct ReplayEntryInfo {
    /// 磁盘上的回放文件名（通常为 Unix 秒字符串，不含扩展名）。
    pub file_name: String,
    /// UTC `"%Y-%m-%d %H:%M:%S"` 格式化结果；文件名解析失败或时间戳越界时为 `""`。
    pub replay_name: String,
    /// 最新一条 `GameNameInfo` 事件给出的对局名；为空时该回放会被跳过。
    pub game_name: String,
    /// 最新一条 `TurnLimitInfo`（默认 `None`；为 `Some(n)` 时清空 `TimeModeButton` 图标并显示 `n`）。
    pub turn_limit: Option<u32>,
    /// 最新一条 `FunctionModeInfo`（默认 [`DEFAULT_FUNCTION_MODE`]）。
    pub function_mode: FunctionMode,
    /// 最新一条 `TurnModeInfo`（默认 [`DEFAULT_TURN_MODE`]）。
    pub turn_mode: TurnMode,
    /// 最新一条 `AxisModeInfo`（默认 [`DEFAULT_AXIS_MODE`]）。
    pub axis_mode: AxisMode,
    /// 最新一条 `TimeModeInfo`（默认 [`DEFAULT_TIME_MODE`]）。
    pub time_mode: TimeMode,
}

impl ReplayEntryInfo {
    /// 按原版机器码初始化的默认值构造空条目（**逐位**）。
    pub fn with_defaults(file_name: String) -> Self {
        Self {
            file_name,
            replay_name: String::new(),
            game_name: String::new(),
            axis_mode: DEFAULT_AXIS_MODE,
            function_mode: DEFAULT_FUNCTION_MODE,
            turn_mode: DEFAULT_TURN_MODE,
            time_mode: DEFAULT_TIME_MODE,
            turn_limit: None,
        }
    }
}

/// 按原版规则把回放文件名解析为 `i64` Unix 秒并格式化成 UTC `"%Y-%m-%d %H:%M:%S"`（**逐位**）。
///
/// 规则：
/// * 支持 Rust `i64::from_str` 接受的十进制整数（含可选前导 `+`/`-` 与溢出校验）；
/// * 使用 `chrono::DateTime::from_timestamp(secs, 0)`（UTC）；
/// * 任何解析失败或日期越界均返回空字符串 `""`（不回退为原文件名）。
pub fn format_replay_timestamp(file_name: &str) -> String {
    let Ok(secs) = file_name.parse::<i64>() else {
        return String::new();
    };
    let Some(dt) = chrono::DateTime::from_timestamp(secs, 0) else {
        return String::new();
    };
    dt.format(TIMESTAMP_FORMAT).to_string()
}

/// 扫描回放事件流并提取 [`ReplayEntryInfo`]。
///
/// 仅消费 6 种元数据事件（同名事件后出现者覆盖先出现者）：
/// * `GameNameInfo` → `game_name`
/// * `AxisModeInfo` → `axis_mode`
/// * `FunctionModeInfo` → `function_mode`
/// * `TurnModeInfo` → `turn_mode`
/// * `TimeModeInfo` → `time_mode`
/// * `TurnLimitInfo` → `turn_limit`（`Some(u32)` 或 `None`）
pub fn extract_replay_entry_info(file_name: &str, events: &[EventInfo]) -> ReplayEntryInfo {
    replay_entry(file_name.to_owned(), events.iter().cloned())
}

// 0x4c754e..0x4c7792 消费 80 字节的事件，0x4c7626 将名称所有权移入条目。
fn replay_entry(file_name: String, events: impl IntoIterator<Item = EventInfo>) -> ReplayEntryInfo {
    let mut info = ReplayEntryInfo::with_defaults(file_name);
    info.replay_name = format_replay_timestamp(&info.file_name);

    use crate::graphwar_event::GraphwarEvent;
    for ev in events {
        match ev.event {
            GraphwarEvent::GameNameInfo(e) => info.game_name = e.game_name,
            GraphwarEvent::AxisModeInfo(e) => info.axis_mode = e.axis_mode,
            GraphwarEvent::FunctionModeInfo(e) => info.function_mode = e.function_mode,
            GraphwarEvent::TurnModeInfo(e) => info.turn_mode = e.turn_mode,
            GraphwarEvent::TimeModeInfo(e) => info.time_mode = e.time_mode,
            GraphwarEvent::TurnLimitInfo(e) => info.turn_limit = e.turn_limit,
            _ => {}
        }
    }
    info
}

/// 0x4c7c63 分配 40 字节，0x4c7cce 安装 vtable 0x95f150。
/// 只捕获发送端和文件名。目录由场景边界传入，返回值供路径跟踪使用。
pub type ReplaySelection = Box<dyn FnMut(&mut dyn ReplayFiles) -> bool>;

#[repr(C)]
struct ReplayCapture {
    replay_tx: Sender<LoadedGame>,
    file_name: String,
}

/// Linux 0x4c6b40 构造，0x4c6c50 调用 Rc::new_cyclic_in 单态化实例
/// 0x523410。根节点持有接收端，控制器自己的弱引用不延长生命周期。
#[repr(C)]
#[derive(Debug)]
pub struct GraphwarReplayScreenControl<N = ReplayRowId, C = ReplayRowId> {
    replay_tx: Sender<LoadedGame>,
    replay_reader: GraphwarReplayReader,
    pending_replays: VecDeque<String>,
    self_weak: Weak<RefCell<Self>>,
    entries: HashMap<String, N>,
    root_node: N,
    replays_container: C,
}

#[cfg(target_pointer_width = "64")]
const _: () = {
    use core::mem::{offset_of, size_of};
    type Controller = GraphwarReplayScreenControl;
    assert!(size_of::<Controller>() == STRUCT_SIZE);
    assert!(size_of::<RefCell<Controller>>() + 16 == RC_INNER_SIZE);
    assert!(offset_of!(Controller, replay_tx) == 0);
    assert!(offset_of!(Controller, replay_reader) == 16);
    assert!(offset_of!(Controller, pending_replays) == 40);
    assert!(offset_of!(Controller, self_weak) == 72);
    assert!(offset_of!(Controller, entries) == 80);
    assert!(offset_of!(Controller, root_node) == 128);
    assert!(offset_of!(Controller, replays_container) == 144);
    assert!(size_of::<(String, ReplayRowId)>() == 40);
    assert!(size_of::<ReplayCapture>() == 40);
    assert!(offset_of!(ReplayCapture, file_name) == 16);
    assert!(size_of::<ReplayEntryInfo>() == ENTRY_INFO_SIZE);
    assert!(offset_of!(ReplayEntryInfo, file_name) == 0);
    assert!(offset_of!(ReplayEntryInfo, replay_name) == 24);
    assert!(offset_of!(ReplayEntryInfo, game_name) == 48);
    assert!(offset_of!(ReplayEntryInfo, turn_limit) == 72);
    assert!(offset_of!(ReplayEntryInfo, function_mode) == 80);
    assert!(offset_of!(ReplayEntryInfo, turn_mode) == 81);
    assert!(offset_of!(ReplayEntryInfo, axis_mode) == 82);
    assert!(offset_of!(ReplayEntryInfo, time_mode) == 83);
};

impl<N: Clone, C> GraphwarReplayScreenControl<N, C> {
    /// 0x3a4046 → 0x4c6b40。缺少场景时宿主可以放弃挂载。
    pub fn new(
        root_node: N,
        host: &mut impl ReplayScreenHost<Node = N, Container = C>,
    ) -> Option<(Rc<RefCell<Self>>, Receiver<LoadedGame>)> {
        let (replay_tx, rx) = mpsc::channel();
        let replays_container = host.find_replays_container(&root_node)?;
        let control = Rc::new_cyclic(|weak| {
            RefCell::new(Self {
                replay_tx,
                replay_reader: GraphwarReplayReader::default(),
                pending_replays: VecDeque::new(),
                self_weak: weak.clone(),
                entries: HashMap::new(),
                root_node,
                replays_container,
            })
        });
        Some((control, rx))
    }

    pub fn reader(&self) -> &GraphwarReplayReader {
        &self.replay_reader
    }

    pub fn pending_replays(&self) -> &VecDeque<String> {
        &self.pending_replays
    }

    pub fn entry_count(&self) -> usize {
        self.entries.len()
    }

    pub fn row_id_of(&self, file_name: &str) -> Option<&N> {
        self.entries.get(file_name)
    }

    /// 0x4c6cc0。先逐行 queue_free，再清映射。目录原序留在读取器里，
    /// 0x4c6ee8 逐个克隆文件名到反向队列，旧队列尚未处理的部分也会被丢弃。
    pub fn update(&mut self, host: &mut impl ReplayScreenHost<Node = N, Container = C>) -> usize {
        let freed = self.entries.len();
        for row in self.entries.values_mut() {
            host.queue_free_row(row);
        }
        self.entries.clear();
        self.replay_reader.load_games(host.load_games());
        self.pending_replays.clear();
        for name in self.replay_reader.games.iter().rev() {
            self.pending_replays.push_back(name.clone());
        }
        freed
    }

    /// 0x4c6f40。即使当前文件被跳过，也要等下一帧才取下一项。
    pub fn process(
        &mut self,
        host: &mut impl ReplayScreenHost<Node = N, Container = C>,
    ) -> ReplayProcessStep<N> {
        let Some(file_name) = self.pending_replays.pop_front() else {
            return ReplayProcessStep::Idle;
        };
        self.update_replay_list(host, file_name)
    }

    /// 〔观测〕Mac 八个切片的 update_replay_list::{closure#0} 和 Android
    /// 0x4cac88 具名。Linux 的 0x4c6f40 已内联父方法，分界在取名后为推断。
    fn update_replay_list(
        &mut self,
        host: &mut impl ReplayScreenHost<Node = N, Container = C>,
        file_name: String,
    ) -> ReplayProcessStep<N> {
        let events = host.load_game(&self.replay_reader, &file_name);
        let info = replay_entry(file_name.clone(), events);
        if info.game_name.is_empty() {
            return ReplayProcessStep::SkippedEmptyGameName { file_name };
        }
        if self.entries.contains_key(&file_name) {
            return ReplayProcessStep::SkippedDuplicate { file_name };
        }

        let capture = ReplayCapture {
            replay_tx: self.replay_tx.clone(),
            file_name: file_name.clone(),
        };
        // 0x4c69a0。每次都重新读目录和文件，即使目录里已无该名字仍打开并发送。
        // 0x4c6a01 的 send 失败分支直接释放返回的向量。
        let selection: ReplaySelection = Box::new(move |files| {
            let ReplayCapture { replay_tx, file_name } = &capture;
            let mut reader = GraphwarReplayReader::default();
            reader.load_games(files.load_games());
            let events = files.load_game(&reader, file_name);
            replay_tx.send(events).is_ok()
        });
        let row = host.instantiate_replay_row(&mut self.replays_container, &file_name, selection);
        self.entries.insert(file_name, row.clone());
        host.set_replay_name(&row, &info.replay_name);
        host.set_game_name(&row, &info.game_name);
        host.set_axis_mode_icon(&row, info.axis_mode);
        host.set_function_mode_icon(&row, info.function_mode);
        host.set_turn_mode_icon(&row, info.turn_mode);
        // 0x4c84f3 与 0x4c8713 独立查找同一个按钮，第二次在判断限额之前。
        let mut button = host.time_mode_button(&row);
        if host.time_mode_button_text(&button).is_empty() {
            host.set_time_mode_icon(&mut button, info.time_mode);
        }
        let mut button = host.time_mode_button(&row);
        if let Some(limit) = info.turn_limit {
            host.clear_time_mode_icon_and_set_text(&mut button, &limit.to_string());
        }
        ReplayProcessStep::Added { row_id: row, info }
    }
}
