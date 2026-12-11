//! 回放界面控制器：`GraphwarReplayScreenControl` —— **点「回放」进的那一屏**。
//!
//! 证据分级沿用仓库约定：**逐位** / **观测** / **推断** / **未知**。
//! 地址一律写 **vaddr**（Ghidra = vaddr + `0x100000`）。
//!
//! ## 0. 对旧文档假说的否证（逐位，Linux + Windows 2.0.60 + arm64 三侧一致）
//!
//! 本模块早期曾推断「`update_replay_list` 是后台线程解析、`process` 按 60 tick/s 推进播放游标」。
//! 三平台逐指令反汇编**彻底否证**了这两条假说：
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
//! ## 1. 函数清单（4 个，逐位）
//!
//! | 函数 | arm64 vaddr / 字节 | x86 vaddr / 字节 | 职责 | 等级 |
//! |---|---|---|---|---|
//! | `new` | `0x4cadfc` / 240 | 内联 + `Rc::new_cyclic_in` | 建 `mpmc` 通道、找 `ReplaysContainer`、返回 `(Rc<RefCell<Self>>, Receiver)` | 逐位 |
//! | `update` | `0x4caeec` / 588 | `0x4c6ce0` | 对旧行 `queue_free` 并清空 `entries` → `load_games()` → 清空并**逆序**压入 `pending_replays` | 逐位 |
//! | `update_replay_list::{{closure}}` | `0x4cac88` / 372 | `0x4c69a0` | `PlayReplayButton` 回调：重读该回放并 `send(Vec<EventInfo>)` | 逐位 |
//! | `process` | `0x4cb138` / 6760 | `0x4c6f40` / 8784 | 主线程每帧弹 1 份回放 → 解析时间戳与 6 类元数据事件 → 建行并填 UI | 逐位 |
//!
//! ## 2. 结构体布局（逐位，`RcInner = 0xb8`，结构体本体 = `0xa0`）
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
//! ## 3. `ReplayEntryInfo`（逐位，`0x58` 字节）与 `process` 逐步骤语义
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

use std::collections::{HashMap, VecDeque};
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

/// 回放列表行句柄 id（Godot 宿主可将它映射到 `Gd<Node>`）。
pub type ReplayRowId = u64;

/// 一个回放条目的完整元数据（原版 `ReplayEntryInfo`，8 个字段，**逐位**）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ReplayEntryInfo {
    /// 磁盘上的回放文件名（通常为 Unix 秒字符串，不含扩展名）。
    pub file_name: String,
    /// UTC `"%Y-%m-%d %H:%M:%S"` 格式化结果；文件名解析失败或时间戳越界时为 `""`。
    pub replay_name: String,
    /// 最新一条 `GameNameInfo` 事件给出的对局名；为空时该回放会被跳过。
    pub game_name: String,
    /// 最新一条 `AxisModeInfo`（默认 [`DEFAULT_AXIS_MODE`]）。
    pub axis_mode: AxisMode,
    /// 最新一条 `FunctionModeInfo`（默认 [`DEFAULT_FUNCTION_MODE`]）。
    pub function_mode: FunctionMode,
    /// 最新一条 `TurnModeInfo`（默认 [`DEFAULT_TURN_MODE`]）。
    pub turn_mode: TurnMode,
    /// 最新一条 `TimeModeInfo`（默认 [`DEFAULT_TIME_MODE`]）。
    pub time_mode: TimeMode,
    /// 最新一条 `TurnLimitInfo`（默认 `None`；为 `Some(n)` 时清空 `TimeModeButton` 图标并显示 `n`）。
    pub turn_limit: Option<u32>,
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

/// 把 `EventInfo.event.body` 解析成 JSON 对象。
///
/// 兼容两种输入形态：
/// * `graphwar_replay_reader::parse_event_line` 产出的内层体（不含外层 `{}`）；
/// * 完整 JSON 对象文本（带外层 `{}`）。
fn parse_event_body_json(body: &str) -> Option<serde_json::Value> {
    let trimmed = body.trim();
    if trimmed.starts_with('{') && trimmed.ends_with('}') {
        serde_json::from_str::<serde_json::Value>(trimmed).ok()
    } else {
        serde_json::from_str::<serde_json::Value>(&format!("{{{trimmed}}}")).ok()
    }
}

/// 扫描回放事件流并提取 [`ReplayEntryInfo`]（**逐位**）。
///
/// 仅消费 6 种元数据事件（同名事件后出现者覆盖先出现者）：
/// * `GameNameInfo` → `game_name`
/// * `AxisModeInfo` → `axis_mode`
/// * `FunctionModeInfo` → `function_mode`
/// * `TurnModeInfo` → `turn_mode`
/// * `TimeModeInfo` → `time_mode`
/// * `TurnLimitInfo` → `turn_limit`（`Some(u32)` 或 `None`）
pub fn extract_replay_entry_info(file_name: &str, events: &[EventInfo]) -> ReplayEntryInfo {
    let mut info = ReplayEntryInfo::with_defaults(file_name.to_string());
    info.replay_name = format_replay_timestamp(file_name);

    for ev in events {
        match ev.event.name.as_str() {
            "GameNameInfo" => {
                if let Some(val) = parse_event_body_json(&ev.event.body) {
                    if let Some(name) = val.get("game_name").and_then(|v| v.as_str()) {
                        info.game_name = name.to_string();
                    }
                }
            }
            "AxisModeInfo" => {
                if let Some(val) = parse_event_body_json(&ev.event.body) {
                    if let Some(mode) = val
                        .get("axis_mode")
                        .and_then(|v| v.as_str())
                        .and_then(AxisMode::from_str)
                    {
                        info.axis_mode = mode;
                    }
                }
            }
            "FunctionModeInfo" => {
                if let Some(val) = parse_event_body_json(&ev.event.body) {
                    if let Some(mode) = val
                        .get("function_mode")
                        .and_then(|v| v.as_str())
                        .and_then(FunctionMode::from_str)
                    {
                        info.function_mode = mode;
                    }
                }
            }
            "TurnModeInfo" => {
                if let Some(val) = parse_event_body_json(&ev.event.body) {
                    if let Some(mode) = val
                        .get("turn_mode")
                        .and_then(|v| v.as_str())
                        .and_then(TurnMode::from_str)
                    {
                        info.turn_mode = mode;
                    }
                }
            }
            "TimeModeInfo" => {
                if let Some(val) = parse_event_body_json(&ev.event.body) {
                    if let Some(mode) = val
                        .get("time_mode")
                        .and_then(|v| v.as_str())
                        .and_then(TimeMode::from_str)
                    {
                        info.time_mode = mode;
                    }
                }
            }
            "TurnLimitInfo" => {
                if let Some(val) = parse_event_body_json(&ev.event.body) {
                    if let Some(raw) = val.get("turn_limit") {
                        if raw.is_null() {
                            info.turn_limit = None;
                        } else if let Some(n) =
                            raw.as_u64().and_then(|x| u32::try_from(x).ok())
                        {
                            info.turn_limit = Some(n);
                        }
                    }
                }
            }
            _ => {}
        }
    }

    info
}

/// 单帧 [`GraphwarReplayScreenControl::process`] 的执行结果。
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ReplayProcessStep {
    /// 待加载队列 `pending_replays` 为空：本帧无操作。
    Idle,
    /// 弹出 1 份回放并解析，但 `game_name` 为空：按原版守卫跳过，不实例化行。
    SkippedEmptyGameName { file_name: String },
    /// 弹出 1 份回放并解析，但 `entries` 中已存在同 `file_name`：按原版守卫跳过，不重复建行。
    SkippedDuplicate { file_name: String },
    /// 弹出 1 份回放并在主线程完成建行与字段填充。
    Added {
        row_id: ReplayRowId,
        info: ReplayEntryInfo,
    },
}

/// Godot 宿主桥接 trait：供 Wave 2B/3 将 [`GraphwarReplayScreenControl`] 挂载到真实
/// `res://replay_lobby.tscn` 与 `res://replay_entry.tscn` 节点树上，同时允许纯 Rust 测试验证全部行为。
pub trait ReplayScreenHost {
    /// 在 `new` 中查找 `"ReplaysContainer"` 容器节点（`get_node_by_name_rec`）。
    fn find_replays_container(&mut self) -> bool {
        true
    }

    /// `GraphwarReplayReader::load_games()`：返回 `user://replays/` 目录下的文件名列表。
    fn load_games(&mut self) -> Vec<String>;

    /// `GraphwarReplayReader::load_game(file_name)`：读取并解析单份回放文件。
    fn load_game(&mut self, file_name: &str) -> LoadedGame;

    /// 对清空的旧行调用 `Node::queue_free()`。
    fn queue_free_row(&mut self, row_id: ReplayRowId);

    /// 加载 `res://replay_entry.tscn`、`instantiate_as()`、挂进 `ReplaysContainer`，
    /// 并给 `"PlayReplayButton"` 注册点击回调（携带 `replay_tx` 与 `file_name`）。
    fn instantiate_replay_row(
        &mut self,
        row_id: ReplayRowId,
        file_name: &str,
        replay_tx: Sender<LoadedGame>,
    );

    /// 设置 `"ReplayName"` 标签文本（`Label::set_text`）。
    fn set_replay_name(&mut self, row_id: ReplayRowId, text: &str);

    /// 设置 `"GameName"` 标签文本（`Label::set_text`）。
    fn set_game_name(&mut self, row_id: ReplayRowId, text: &str);

    /// 设置 `"AxisModeButton"` 图标（`Button::set_button_icon`）。
    fn set_axis_mode_icon(&mut self, row_id: ReplayRowId, mode: AxisMode);

    /// 设置 `"FunctionModeButton"` 图标（`Button::set_button_icon`）。
    fn set_function_mode_icon(&mut self, row_id: ReplayRowId, mode: FunctionMode);

    /// 设置 `"TurnModeButton"` 图标（`Button::set_button_icon`）。
    fn set_turn_mode_icon(&mut self, row_id: ReplayRowId, mode: TurnMode);

    /// 读取 `"TimeModeButton"` 当前文本（`Button::get_text()`）。
    ///
    /// 原版在写 `time_mode` 图标前先检查 `get_text() == ""`，为空时才设置时间模式图标。
    fn time_mode_button_text(&self, row_id: ReplayRowId) -> String;

    /// 设置 `"TimeModeButton"` 图标（`Button::set_button_icon`）。
    fn set_time_mode_icon(&mut self, row_id: ReplayRowId, mode: TimeMode);

    /// 当 `TurnLimitInfo` 为 `Some(limit)` 时：
    /// 先 `Object::call("set_button_icon", &[Variant::nil()])` 清空图标，再 `Button::set_text(text)`。
    fn clear_time_mode_icon_and_set_text(&mut self, row_id: ReplayRowId, text: &str);
}

/// 回放屏控制器（原版 `GraphwarReplayScreenControl`，主线程分帧加载核心）。
///
/// 对应原版关键状态：
/// * `replay_tx`：点击 `PlayReplayButton` 时把选中的 `Vec<EventInfo>` 发往 `GraphwarRootNode`；
/// * `pending_replays`：`update()` 逆序填入的待加载队列，`process()` 每帧弹出 1 份；
/// * `entries`：已上屏的 `file_name -> row_id` 映射（兼做重复文件名守卫）；
/// * `entry_infos`：已上屏条目的元数据镜像（供查询与验收）。
#[derive(Debug)]
pub struct GraphwarReplayScreenControl {
    replay_tx: Sender<LoadedGame>,
    replay_rx: Option<Receiver<LoadedGame>>,
    pending_replays: VecDeque<String>,
    entries: HashMap<String, ReplayRowId>,
    entry_infos: HashMap<String, ReplayEntryInfo>,
    next_row_id: ReplayRowId,
    container_found: bool,
}

impl Default for GraphwarReplayScreenControl {
    fn default() -> Self {
        Self::new()
    }
}

impl GraphwarReplayScreenControl {
    /// 便捷构造：建内部通道（接收端留在本对象内，可用 [`Self::try_recv_selected_replay`] 读取）。
    pub fn new() -> Self {
        let (replay_tx, replay_rx) = mpsc::channel();
        Self {
            replay_tx,
            replay_rx: Some(replay_rx),
            pending_replays: VecDeque::new(),
            entries: HashMap::new(),
            entry_infos: HashMap::new(),
            next_row_id: 1,
            container_found: true,
        }
    }

    /// 原版风格构造：返回 `(Self, Receiver<Vec<EventInfo>>)`，接收端交由 `GraphwarRootNode` 持有（**逐位**）。
    pub fn new_with_channel() -> (Self, Receiver<LoadedGame>) {
        let (replay_tx, replay_rx) = mpsc::channel();
        let ctrl = Self {
            replay_tx,
            replay_rx: None,
            pending_replays: VecDeque::new(),
            entries: HashMap::new(),
            entry_infos: HashMap::new(),
            next_row_id: 1,
            container_found: true,
        };
        (ctrl, replay_rx)
    }

    /// 宿主驱动版 `new`：查找 `"ReplaysContainer"` 并建通道返回 `(Self, Receiver)`（**逐位**）。
    pub fn new_with_host<H: ReplayScreenHost>(host: &mut H) -> (Self, Receiver<LoadedGame>) {
        let container_found = host.find_replays_container();
        let (mut ctrl, rx) = Self::new_with_channel();
        ctrl.container_found = container_found;
        (ctrl, rx)
    }

    /// `new_with_host` 是否成功定位 `"ReplaysContainer"`。
    pub fn container_found(&self) -> bool {
        self.container_found
    }

    /// 克隆发送端（供 `PlayReplayButton` 回调捕获）。
    pub fn replay_sender(&self) -> Sender<LoadedGame> {
        self.replay_tx.clone()
    }

    /// 若由 [`Self::new`] 构造，非阻塞取出一条由 `PlayReplayButton` 送来的回放事件流。
    pub fn try_recv_selected_replay(&self) -> Option<LoadedGame> {
        self.replay_rx.as_ref()?.try_recv().ok()
    }

    /// 当前待在主线程逐帧加载的队列（队首 = 下一帧将要弹出的文件名）。
    pub fn pending_replays(&self) -> &VecDeque<String> {
        &self.pending_replays
    }

    /// 当前已上屏的回放行数量。
    pub fn entry_count(&self) -> usize {
        self.entries.len()
    }

    /// 判断某文件名是否已上屏。
    pub fn contains_entry(&self, file_name: &str) -> bool {
        self.entries.contains_key(file_name)
    }

    /// 查询某文件名的行句柄。
    pub fn row_id_of(&self, file_name: &str) -> Option<ReplayRowId> {
        self.entries.get(file_name).copied()
    }

    /// 查询某文件名已解析并上屏的 [`ReplayEntryInfo`]。
    pub fn entry_info(&self, file_name: &str) -> Option<&ReplayEntryInfo> {
        self.entry_infos.get(file_name)
    }

    /// 原版 `GraphwarReplayScreenControl::update`（点击 `"replay"` 按钮进入回放屏时调用，**逐位**）：
    ///
    /// 1. 对 `self.entries` 中全部已有行调用 `host.queue_free_row(row_id)` 并清空映射；
    /// 2. 调用 `host.load_games()` 获取回放文件名列表；
    /// 3. 清空 `self.pending_replays`；
    /// 4. 按 `games.into_iter().rev()` **逆序**压入 `self.pending_replays` 队尾（最新时间戳排最前）。
    pub fn update<H: ReplayScreenHost>(&mut self, host: &mut H) -> Vec<ReplayRowId> {
        let mut freed = Vec::with_capacity(self.entries.len());
        for (_, row_id) in self.entries.drain() {
            host.queue_free_row(row_id);
            freed.push(row_id);
        }
        self.entry_infos.clear();

        let games = host.load_games();
        self.pending_replays.clear();
        for name in games.into_iter().rev() {
            self.pending_replays.push_back(name);
        }
        freed
    }

    /// 原版 `GraphwarReplayScreenControl::process`（由 `GraphwarRootNode::process` 每帧调用，**逐位**）：
    ///
    /// 主线程每帧最多从 `pending_replays` 队首弹出 **1 份**回放并完成加载与行创建：
    /// 1. `pop_front()` 为空 → 返回 [`ReplayProcessStep::Idle`]；
    /// 2. 调用 `host.load_game(&file_name)` → [`extract_replay_entry_info`]；
    /// 3. 守卫 ①：`info.game_name.is_empty()` → 跳过，不建行；
    /// 4. 守卫 ②：`self.entries.contains_key(&info.file_name)` → 跳过，不建重复行；
    /// 5. 实例化 `res://replay_entry.tscn` 并挂 `PlayReplayButton` 回调 → 写入 `entries` →
    ///    依次写 `ReplayName`、`GameName`、`AxisModeButton`、`FunctionModeButton`、`TurnModeButton`；
    /// 6. `TimeModeButton`：先检查 `get_text().is_empty()`，为空则设置 `time_mode` 图标；
    ///    随后若 `turn_limit` 为 `Some(limit)`，清空图标并把文本设为 `limit.to_string()`。
    pub fn process<H: ReplayScreenHost>(&mut self, host: &mut H) -> ReplayProcessStep {
        let Some(file_name) = self.pending_replays.pop_front() else {
            return ReplayProcessStep::Idle;
        };

        let events = host.load_game(&file_name);
        let info = extract_replay_entry_info(&file_name, &events);

        if info.game_name.is_empty() {
            return ReplayProcessStep::SkippedEmptyGameName { file_name };
        }
        if self.entries.contains_key(&info.file_name) {
            return ReplayProcessStep::SkippedDuplicate { file_name };
        }

        let row_id = self.next_row_id;
        self.next_row_id += 1;

        host.instantiate_replay_row(row_id, &info.file_name, self.replay_tx.clone());
        self.entries.insert(info.file_name.clone(), row_id);
        self.entry_infos.insert(info.file_name.clone(), info.clone());

        host.set_replay_name(row_id, &info.replay_name);
        host.set_game_name(row_id, &info.game_name);
        host.set_axis_mode_icon(row_id, info.axis_mode);
        host.set_function_mode_icon(row_id, info.function_mode);
        host.set_turn_mode_icon(row_id, info.turn_mode);

        if host.time_mode_button_text(row_id).is_empty() {
            host.set_time_mode_icon(row_id, info.time_mode);
        }
        if let Some(limit) = info.turn_limit {
            host.clear_time_mode_icon_and_set_text(row_id, &limit.to_string());
        }

        ReplayProcessStep::Added { row_id, info }
    }

    /// 原版 `PlayReplayButton` 点击回调（`update_replay_list::{{closure}}`，**逐位**）。
    ///
    /// 捕获 `{ replay_tx, file_name }`：点击时先调 `load_games()`，再调 `load_game(file_name)`，
    /// 把加载到的 `Vec<EventInfo>` 发送给 `replay_tx`（由 `GraphwarRootNode` 接收并启动回放播放）。
    pub fn play_replay_clicked<H: ReplayScreenHost>(
        file_name: &str,
        replay_tx: &Sender<LoadedGame>,
        host: &mut H,
    ) -> bool {
        let _ = host.load_games();
        let events = host.load_game(file_name);
        replay_tx.send(events).is_ok()
    }
}

#[cfg(feature = "gdext-bindings")]
pub mod godot_host {
    use std::cell::RefCell;
    use std::collections::HashMap;
    use std::rc::Rc;
    use std::sync::mpsc::{self, Receiver, Sender};

    use godot::classes::file_access::ModeFlags;
    use godot::classes::{
        Button, Control, DirAccess, FileAccess, Label, Node, PackedScene, ResourceLoader,
        VBoxContainer,
    };
    use godot::prelude::*;

    use super::{
        GraphwarReplayScreenControl, LoadedGame, ReplayProcessStep, ReplayRowId, ReplayScreenHost,
        ENTRY_GAME_NAME_LABEL, ENTRY_NAME_LABEL, ENTRY_SCENE, MODE_BUTTONS, PLAY_REPLAY_BUTTON,
        REPLAYS_CONTAINER, SET_BUTTON_ICON,
    };
    use crate::graphwar_button::GraphwarButton;
    use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
    use crate::graphwar_replay_reader::{self, FILE_READ_CAP, REPLAY_DIR};
    use crate::graphwar_texture_loader::GodotTextureLoader;
    use crate::graphwar_turn_manager::TurnMode;

    fn join_replay_path(dir: &str, file_name: &str) -> String {
        if dir.ends_with('/') {
            format!("{dir}{file_name}")
        } else {
            format!("{dir}/{file_name}")
        }
    }

    fn read_replay_files(dir: &str) -> Vec<String> {
        let gdir = GString::from(dir);
        if DirAccess::open(&gdir).is_none() {
            return Vec::new();
        }
        let packed = DirAccess::get_files_at(&gdir);
        let names = packed.as_slice().iter().map(|s| s.to_string());
        graphwar_replay_reader::load_games(names)
    }

    fn read_replay_events(dir: &str, file_name: &str) -> LoadedGame {
        let full_path = join_replay_path(dir, file_name);
        let Some(mut file) = FileAccess::open(&GString::from(full_path.as_str()), ModeFlags::READ)
        else {
            return Vec::new();
        };
        let bytes = file.get_buffer(i64::from(FILE_READ_CAP));
        graphwar_replay_reader::load_game(file_name, bytes.as_slice())
    }

    fn find_row_child(row: &Gd<Node>, name: &str) -> Option<Gd<Node>> {
        row.find_child_ex(name)
            .recursive(true)
            .owned(false)
            .done()
    }

    struct GodotReplayHost<'a> {
        replays_container: &'a mut Gd<VBoxContainer>,
        texture_loader: &'a Rc<RefCell<GodotTextureLoader>>,
        rows: &'a mut HashMap<ReplayRowId, Gd<Node>>,
        scan_dir: &'a str,
        selected_path_tx: &'a Sender<String>,
    }

    impl ReplayScreenHost for GodotReplayHost<'_> {
        fn load_games(&mut self) -> Vec<String> {
            read_replay_files(self.scan_dir)
        }

        fn load_game(&mut self, file_name: &str) -> LoadedGame {
            read_replay_events(self.scan_dir, file_name)
        }

        fn queue_free_row(&mut self, row_id: ReplayRowId) {
            if let Some(mut row) = self.rows.remove(&row_id) {
                row.queue_free();
            }
        }

        fn instantiate_replay_row(
            &mut self,
            row_id: ReplayRowId,
            file_name: &str,
            replay_tx: Sender<LoadedGame>,
        ) {
            let mut loader = ResourceLoader::singleton();
            let mut row = loader
                .load(ENTRY_SCENE)
                .and_then(|res| res.try_cast::<PackedScene>().ok())
                .and_then(|scene| scene.instantiate())
                .unwrap_or_else(|| {
                    let fallback = Control::new_alloc();
                    fallback.upcast::<Node>()
                });

            let full_path = join_replay_path(self.scan_dir, file_name);
            row.set_meta("replay_path", &GString::from(full_path.as_str()).to_variant());
            row.set_meta("replay_file", &GString::from(file_name).to_variant());
            self.replays_container.add_child(&row);

            if let Some(btn_node) = find_row_child(&row, PLAY_REPLAY_BUTTON) {
                if let Ok(mut btn) = btn_node.try_cast::<GraphwarButton>() {
                    let dir_owned = self.scan_dir.to_owned();
                    let name_owned = file_name.to_owned();
                    let full_owned = full_path.clone();
                    let path_tx = self.selected_path_tx.clone();
                    btn.bind_mut().push_subscriber(Box::new(move |_text: &str| {
                        let _ = read_replay_files(&dir_owned);
                        let events = read_replay_events(&dir_owned, &name_owned);
                        let _ = replay_tx.send(events);
                        let _ = path_tx.send(full_owned.clone());
                    }));
                }
            }
            self.rows.insert(row_id, row);
        }

        fn set_replay_name(&mut self, row_id: ReplayRowId, text: &str) {
            if let Some(row) = self.rows.get(&row_id) {
                if let Some(node) = find_row_child(row, ENTRY_NAME_LABEL) {
                    if let Ok(mut label) = node.try_cast::<Label>() {
                        label.set_text(&GString::from(text));
                    }
                }
            }
        }

        fn set_game_name(&mut self, row_id: ReplayRowId, text: &str) {
            if let Some(row) = self.rows.get(&row_id) {
                if let Some(node) = find_row_child(row, ENTRY_GAME_NAME_LABEL) {
                    if let Ok(mut label) = node.try_cast::<Label>() {
                        label.set_text(&GString::from(text));
                    }
                }
            }
        }

        fn set_axis_mode_icon(&mut self, row_id: ReplayRowId, mode: AxisMode) {
            if let Some(row) = self.rows.get(&row_id) {
                if let Some(node) = find_row_child(row, MODE_BUTTONS[0]) {
                    if let Ok(mut btn) = node.try_cast::<Button>() {
                        if let Some(tex) = self
                            .texture_loader
                            .borrow()
                            .get_axis_mode_texture(mode as u8)
                        {
                            btn.set_button_icon(&tex);
                        }
                    }
                }
            }
        }

        fn set_function_mode_icon(&mut self, row_id: ReplayRowId, mode: FunctionMode) {
            if let Some(row) = self.rows.get(&row_id) {
                if let Some(node) = find_row_child(row, MODE_BUTTONS[1]) {
                    if let Ok(mut btn) = node.try_cast::<Button>() {
                        if let Some(tex) = self
                            .texture_loader
                            .borrow()
                            .get_function_mode_texture(mode as u8)
                        {
                            btn.set_button_icon(&tex);
                        }
                    }
                }
            }
        }

        fn set_turn_mode_icon(&mut self, row_id: ReplayRowId, mode: TurnMode) {
            if let Some(row) = self.rows.get(&row_id) {
                if let Some(node) = find_row_child(row, MODE_BUTTONS[2]) {
                    if let Ok(mut btn) = node.try_cast::<Button>() {
                        if let Some(tex) = self
                            .texture_loader
                            .borrow()
                            .get_turn_mode_texture(mode as u8)
                        {
                            btn.set_button_icon(&tex);
                        }
                    }
                }
            }
        }

        fn time_mode_button_text(&self, row_id: ReplayRowId) -> String {
            self.rows
                .get(&row_id)
                .and_then(|row| find_row_child(row, MODE_BUTTONS[3]))
                .and_then(|node| node.try_cast::<Button>().ok())
                .map(|btn| btn.get_text().to_string())
                .unwrap_or_default()
        }

        fn set_time_mode_icon(&mut self, row_id: ReplayRowId, mode: TimeMode) {
            if let Some(row) = self.rows.get(&row_id) {
                if let Some(node) = find_row_child(row, MODE_BUTTONS[3]) {
                    if let Ok(mut btn) = node.try_cast::<Button>() {
                        if let Some(tex) = self
                            .texture_loader
                            .borrow()
                            .get_time_mode_texture(mode as u8)
                        {
                            btn.set_button_icon(&tex);
                        }
                    }
                }
            }
        }

        fn clear_time_mode_icon_and_set_text(&mut self, row_id: ReplayRowId, text: &str) {
            if let Some(row) = self.rows.get(&row_id) {
                if let Some(node) = find_row_child(row, MODE_BUTTONS[3]) {
                    if let Ok(mut btn) = node.try_cast::<Button>() {
                        btn.call(SET_BUTTON_ICON, &[Variant::nil()]);
                        btn.set_text(&GString::from(text));
                    }
                }
            }
        }
    }

    /// 挂在真实 `replay_lobby.tscn` 节点树上的实时 `GraphwarReplayScreenControl` 控制器。
    pub struct LiveReplayScreenControl {
        core: GraphwarReplayScreenControl,
        replays_container: Gd<VBoxContainer>,
        texture_loader: Rc<RefCell<GodotTextureLoader>>,
        rows: HashMap<ReplayRowId, Gd<Node>>,
        scan_dir: String,
        selected_path_tx: Sender<String>,
    }

    impl LiveReplayScreenControl {
        /// 在场景树中定位 `ReplaysContainer` 并构建主线程每帧 1 条的实时回放列表控制器。
        pub fn mount(
            root_scope: &Gd<Node>,
            texture_loader: Rc<RefCell<GodotTextureLoader>>,
        ) -> Option<(Rc<RefCell<Self>>, Receiver<LoadedGame>, Receiver<String>)> {
            let replays_container = root_scope
                .find_child_ex(REPLAYS_CONTAINER)
                .recursive(true)
                .owned(false)
                .done()?
                .try_cast::<VBoxContainer>()
                .ok()?;

            let (core, replay_rx) = GraphwarReplayScreenControl::new_with_channel();
            let (selected_path_tx, selected_path_rx) = mpsc::channel();
            let ctrl = Rc::new(RefCell::new(Self {
                core,
                replays_container,
                texture_loader,
                rows: HashMap::new(),
                scan_dir: REPLAY_DIR.to_owned(),
                selected_path_tx,
            }));
            Some((ctrl, replay_rx, selected_path_rx))
        }

        /// 覆盖扫描目录（传入空串恢复默认 `user://replays/`）并立即触发一次 `update()`。
        pub fn set_scan_dir(&mut self, dir: &str) {
            let trimmed = dir.trim();
            self.scan_dir = if trimmed.is_empty() {
                REPLAY_DIR.to_owned()
            } else {
                trimmed.to_owned()
            };
            let _ = self.update();
        }

        /// 对应原版 `update`：清理旧行并把目录文件逆序压入主线程待加载队列。
        pub fn update(&mut self) -> Vec<ReplayRowId> {
            let mut host = GodotReplayHost {
                replays_container: &mut self.replays_container,
                texture_loader: &self.texture_loader,
                rows: &mut self.rows,
                scan_dir: &self.scan_dir,
                selected_path_tx: &self.selected_path_tx,
            };
            self.core.update(&mut host)
        }

        /// 对应原版 `process`：主线程每帧最多弹出并渲染 1 份回放条目。
        pub fn process(&mut self) -> ReplayProcessStep {
            let mut host = GodotReplayHost {
                replays_container: &mut self.replays_container,
                texture_loader: &self.texture_loader,
                rows: &mut self.rows,
                scan_dir: &self.scan_dir,
                selected_path_tx: &self.selected_path_tx,
            };
            self.core.process(&mut host)
        }

        /// 已渲染上屏的回放条目数。
        pub fn entry_count(&self) -> usize {
            self.core.entry_count()
        }

        /// 队列中尚未渲染的待加载回放数。
        pub fn pending_count(&self) -> usize {
            self.core.pending_replays().len()
        }

        /// 当前扫描目录路径。
        pub fn scan_dir(&self) -> &str {
            &self.scan_dir
        }
    }
}
