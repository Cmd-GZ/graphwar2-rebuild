//! `graphwar_server_broker_handler`：**Global 一路的房间表**——浏览大厅时连 broker、
//! 把 `GameInfo` 累积成表，供大厅读。
//!
//! 证据分级沿用仓库约定：**逐位验证** / **观测** / **推断** / **未知**。
//! 地址一律写 **vaddr**（Ghidra = vaddr + `0x100000`）。
//!
//! ## 1. 无 Location 的入口
//!
//! **观测**。Linux `0x515521`、`0x51552d` 经 GOT `0x9bbd58`、`0x9bbd68`
//! 依次到 `new` 和 `start`。Android `0x4077f0`、`0x4077fc` 分别调 `0x489d64`、
//! `0x489fa8`。两个后端均先检查 `+0x228`，调用返回后装入 56 字节。
//! `tools/broker_lifetime_oracle.py` 在两端从后端入口执行到线程分离，接着把
//! 捕获的 40 字节交给线程虚表入口（Linux `0x43b210`，Android `0x491590`）。
//! `tools/room_lookup_oracle.py` 从两端 JoinButton 回调和单独查表入口核对返回值。
//!
//! ## 2. 处理器与共享连接
//!
//! | 偏移 | 用途 | 证据 |
//! |---|---|---|
//! | +0 | 共享连接的 Arc 指针 | `0x4585e0`、`0x489d64` 分配 80 字节，强弱计数初始均为 1 |
//! | +8 | 房间表（ctrl、mask、growth_left、len、两颗种子） | `0x458030`、`0x489b98` 查表，返回桶内 +32 |
//! | Arc +16 | Mutex | `0x4586d0`、`0x489e50` 持锁释放已安装连接 |
//! | Arc +24 | 可空客户端，纳秒位于 Arc +32，空值为十亿 | `0x437faa`、`0x48e500` |
//!
//! **观测**。Global 表的桶为 32 字节地址和 72 字节 GameInfo。LAN 额外
//! 保存 16 字节时间。空处理器的首字为 0，已装入但尚未连上的处理器首字非零。

//! ## 3. `process` 的一帧（arm64 逐条被调者，**观测**）
//!
//! ```text
//! let _probe = TimeProbe::new();            // 0x48a…，落尾 drop_in_place<time_probe::TimeProbe>
//! let mut guard = self.conn.lock().unwrap();   // Mutex::lock_contended ×2
//! if let Some(client) = &mut *guard {
//!     client.process();                     // 0x48a… → ServerBrokerRequestConnectionClient::process
//! }
//! for ev in … {                             // hash_one ×2 + insert / remove_entry ×2
//!     match ev { GameInfo if state == Setup => rooms.insert(addr, info),
//!                GameInfo | GameRemoved => rooms.remove(addr), _ => panic!() }
//! }
//! // TimeProbe::drop：耗时 > 5 ms 才打印（0.005 = 0x3f747ae147ae147b）
//! ```
//!
//! * `hashbrown::HashMap::insert` 与 `RawTable::remove_entry` **成对出现** ⇒ 表既增也删，
//!   与 `_scaffold::broker` 的 `GameInfo` / `GameRemoved` 两条事件一一对应
//!   （线上形状见 `docs/09-network.md` §4.2，非 Setup 的 GameInfo 也走删除分支）；
//! * `Instant::now` + `Instant::elapsed` + 常量 **`0.005`**（`0.179fa0`）⇒ `TimeProbe`
//!   的 5 ms 阈值：**这是原版留在里面的计时打印**，不是业务逻辑（**推断**：
//!   `TimeProbe` 是游戏自己的小类型，`drop_in_place<time_probe::TimeProbe>` 有符号）。
//!
//! ## 4. 与 LAN 那一路的分工（`docs/09-network.md` §4.2）
//!
//! | | LAN（`graphwar_lan_broadcaster_v6`） | Global（本模块） |
//! |---|---|---|
//! | 传输 | UDP + IPv6 组播 `ff02::1` | **TCP** + `u16` 大端帧（`graphwar_stream_buffer`） |
//! | 谁发 | 自己广播 | 连 **broker**，由它转发 |
//! | 表键 | **发送方** `SocketAddr`（广播里带 `address`） | **房间** `SocketAddr`（`GameInfo` 里带 `address`） |
//! | 过期 | 10 s（本地 TTL） | 非 Setup 的 `GameInfo` 或 `GameRemoved` 删除，断开清表。Windows 目录对提供端有单独 60 秒心跳窗口 |
//! | 线程 | 无（每帧跑在 `process` 里） | **有**：`start` 在分离线程中建连，写首帧后把连接交给 `process` |
//!
//! 两条路最终在 `IVBoxContainer::process`（`0x450c20`）里汇成同一张 9 字段表
//! （`docs/09-network.md` §5）。
//!
//! ## 5. 地址与线程生命周期
//!
//! * Linux `0x437cff` 在没有显式地址时调用 `0x4581d0`，读取目录、去掉首尾空白并解析
//!   `SocketAddr`。失败走 `0x43802a` 返回。显式地址直接跳到建连路径。见
//!   `tools/broker_address_oracle.py` 及 `docs/09-network.md` §4.2。
//! * `start` 放弃 `JoinHandle`（Android `0x48a020`）。连接线程写完首帧后安装共享连接并
//!   结束，后续读取由大厅线程的 `process` 驱动。Windows 提供端超时见 `docs/06-verification.md` §132。
//! * 线程晚于停止才完成时，只能写入它持有的旧 Arc，最后一次释放会关闭旧连接。

use std::collections::HashMap;
use std::net::{SocketAddr, TcpStream};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::Duration;

use crate::graphwar_event::{GraphwarEvent, VersionInfoEvent};
use crate::graphwar_game_info::GameInfo;
use crate::graphwar_lan_vbox::RoomSnapshot;
use crate::server_broker_request_connection::{
    ServerBrokerRequestConnectionClient, CONNECT_TIMEOUT_SECS, VERSION,
};
use crate::graphwar_game_state_manager::GraphwarGameState as GameState;

/// Linux 0x4581e1、Android 0x48e168。仅在未指定地址时发起此 GET。
pub const DEFAULT_BROKER_URL: &str = crate::graphwar_backend::GLOBAL_SERVER_URL;

/// 原版 CLI 帮助文案中的默认示例 broker 端口（`--broker-address`，例如 `127.0.0.1:42970`）。
///
/// 档位：**观测**。
pub const DEFAULT_BROKER_PORT: u16 = 42970;

/// 旧 API 中的常量。此字面量只在事件订阅示例中出现，地址发现失败时直接返回。
pub const FALLBACK_BROKER_ADDR: &str = crate::graphwar_backend::FALLBACK_SOCKET_ADDR;

/// Broker 连接超时（秒），对齐三平台 `TcpStream::connect_timeout` 的 60 秒参数。
///
/// 档位：**逐位**。
pub const BROKER_CONNECT_TIMEOUT_SECS: u64 = CONNECT_TIMEOUT_SECS;

/// 原版首帧中的系统名。Windows 0x180185667..0x18018566e 写入 windows，
/// Linux 0x437e8e 之后写入 linux。
pub const DEFAULT_SYSTEM_NAME: &str = std::env::consts::OS;

/// 根节点从命令行与环境选择来源，处理器只负责在连接线程中解析和建连。
#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) enum BrokerEndpoint {
    Direct(SocketAddr),
    #[cfg(feature = "gdext-bindings")]
    Directory(String),
}

impl BrokerEndpoint {
    fn resolve(&self, _diagnostics: &OnceLock<String>) -> Option<SocketAddr> {
        match self {
            Self::Direct(addr) => Some(*addr),
            #[cfg(feature = "gdext-bindings")]
            Self::Directory(url) => get_global_server_address(url, _diagnostics),
        }
    }
}

// 原版 _print 的四个调用点。网络库错误仅留给复原端的本地测试接口。
enum BrokerFailure<'a> {
    Connect(&'a SocketAddr),
    #[cfg(any(feature = "gdext-bindings", test))]
    Parse(&'a str),
    #[cfg(any(feature = "gdext-bindings", test))]
    Text,
    #[cfg(any(feature = "gdext-bindings", test))]
    Get,
}

impl BrokerFailure<'_> {
    fn format_line(self, utc: &str) -> String {
        let (source, message) = match self {
            Self::Connect(addr) => (62, format!("Failed to connect to broker at {addr}.")),
            #[cfg(any(feature = "gdext-bindings", test))]
            Self::Parse(text) => (73, format!("Failed to parse global server address: {text}.")),
            #[cfg(any(feature = "gdext-bindings", test))]
            Self::Text => (78, crate::graphwar_backend::MSG_NO_GLOBAL_ADDR.to_owned()),
            #[cfg(any(feature = "gdext-bindings", test))]
            Self::Get => (83, crate::graphwar_backend::MSG_NO_GLOBAL_ADDR.to_owned()),
        };
        format!("[{utc}] src/graphwar_server_broker_handler.rs:{source} - {message}")
    }

    fn report(self, diagnostics: &OnceLock<String>, detail: String) {
        println!("{}", self.format_line(&chrono::Utc::now().to_string()));
        let _ = diagnostics.set(detail);
    }
}

/// Linux 0x4581d0..0x4585d8，Android 0x48e178 / 0x48e258，Windows 0x180185135 / 0x180185254。
/// 名称按用途推断。Linux 0x437d04 检查返回的地址，判别值 2 时线程结束。
/// URL 覆盖和额外的错误详情供测试使用。原版使用常量 DEFAULT_BROKER_URL。
#[cfg(feature = "gdext-bindings")]
fn get_global_server_address(url: &str, diagnostics: &OnceLock<String>) -> Option<SocketAddr> {
    let fetch_error = |source: BrokerFailure, err| {
        source.report(diagnostics, format!("{} {err}", crate::graphwar_backend::MSG_NO_GLOBAL_ADDR));
    };
    let response = reqwest::blocking::get(url).map_err(|e| fetch_error(BrokerFailure::Get, e)).ok()?;
    let text = response.text().map_err(|e| fetch_error(BrokerFailure::Text, e)).ok()?;
    // 0x4583e5 → 0x502700，0x4583f0 → 0x92eaf0。报错保留 trim 之前的全文。
    match parse_global_server_address(&text) {
        Ok(addr) => Some(addr),
        Err(err) => {
            BrokerFailure::Parse(&text).report(diagnostics, err);
            None
        }
    }
}

#[cfg(any(feature = "gdext-bindings", test))]
fn parse_global_server_address(text: &str) -> Result<SocketAddr, String> {
    text.trim()
        .parse()
        .map_err(|e| format!("Failed to parse global server address: {e}."))
}

/// 模块路径（`.symtab` 的 mangled 前缀）。档位：**观测**。
pub const MODULE_PATH: &str = "graphwarrust::graphwar_server_broker_handler";

/// 类型名。档位：**观测**。
pub const TYPE_NAME: &str = "GraphwarServerBrokerHandler";

/// 在 `GraphwarBackend` 里的偏移（`Option<…>` 的那个槽）。档位：**观测**（`docs/09-network.md` §4.2）。
pub const BACKEND_OFFSET: usize = 0x228;

/// **观测**。Linux `0x4580c8` / `0x458168`、Android `0x489be4` / `0x489cb0`。
pub const BUCKET_STRIDE: usize = 0x68;

/// `TimeProbe` 的打印阈值（秒）。`0x3f747ae147ae147b` = `0.005`。
///
/// 档位：**逐位**（常量池 `0x179fa0`，`process` 里 `ldr d1,[x8,#0xfa0]`）。
pub const TIME_PROBE_THRESHOLD_SECS: f64 = 0.005;

/// `stop` 的 `Location`（`Mutex::lock().unwrap()` 那一处）。档位：**观测**（唯一锚）。
pub const LOC_STOP: (&str, u32, u32) = ("src/graphwar_server_broker_handler.rs", 90, 52);

/// `process` 的展示锚（它共引用 4 个锚，x86 侧命中 3 个）。档位：**观测**。
pub const LOC_PROCESS: (&str, u32, u32) = ("src/graphwar_server_broker_handler.rs", 98, 105);

/// 连接线程体的 `Location`（与 `server_broker_request_connection.rs:66:42` 在同一个函数里）。
pub const LOC_THREAD_BODY: (&str, u32, u32) = ("src/graphwar_server_broker_handler.rs", 60, 55);

/// 函数地址 / 尺寸表：(名字, arm64 vaddr, arm64 字节, x86 vaddr 或 `None`, x86 字节或 `None`)。
///
/// x86 字节数沿用相邻起点跨度，FDE 的排他上界单列于全局入口表。
pub const FUNCTIONS: &[(&str, u64, usize, Option<u64>, Option<usize>)] = &[
    ("get_game_info", 0x489b98, 460, Some(0x458030), Some(416)),
    ("new", 0x489d64, 236, Some(0x4585e0), Some(240)),
    ("stop", 0x489e50, 344, Some(0x4586d0), Some(288)),
    ("start", 0x489fa8, 208, Some(0x4587f0), Some(224)),
    ("process", 0x48a078, 2088, Some(0x4588d0), Some(2560)),
    (
        "start::{{closure}}",
        0x48e130,
        1984,
        Some(0x437ce0),
        Some(1344),
    ),
];

/// 宿主侧轮询摘要，未写入原版处理器的两个字段。
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct BrokerTickSummary {
    pub frames_read: usize,
    pub inserted: usize,
    pub removed: usize,
    pub unexpected: usize,
    pub disconnected: bool,
}

/// Linux / Android 均为 Arc 在前，房间表在后。后端清槽时按此顺序释放。
#[repr(C)]
#[derive(Debug)]
pub struct GraphwarServerBrokerHandler {
    connection: Arc<Mutex<Option<ServerBrokerRequestConnectionClient>>>,
    pub rooms: HashMap<SocketAddr, GameInfo>,
}

impl Default for GraphwarServerBrokerHandler {
    fn default() -> Self {
        Self::new()
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Applied {
    Inserted,
    Removed,
    NotFound,
    Unexpected,
}

impl GraphwarServerBrokerHandler {
    /// Linux 0x4585e0 / Android 0x489d64。空连接和 RandomState 表只构造一次。
    pub fn new() -> Self {
        Self {
            connection: Arc::new(Mutex::new(None)),
            rooms: HashMap::new(),
        }
    }

    pub fn is_live_connected(&self) -> bool {
        self.connection.lock().unwrap().is_some()
    }

    /// Linux 0x4587f0 / Android 0x489fa8。防重入在后端装槽处。
    /// 原版捕获可选 SocketAddr 和 Arc。宿主另提供测试目录 URL、超时和错误接收端。
    pub(crate) fn start(
        &mut self,
        endpoint: BrokerEndpoint,
        timeout: Duration,
        error: Arc<OnceLock<String>>,
    ) -> std::io::Result<()> {
        let connection = Arc::clone(&self.connection);
        let worker = std::thread::Builder::new().spawn(move || {
            let Some(target) = endpoint.resolve(&error) else {
                return;
            };
            let mut client = match TcpStream::connect_timeout(&target, timeout) {
                Ok(stream) => ServerBrokerRequestConnectionClient::new(stream, target),
                Err(e) => {
                    BrokerFailure::Connect(&target)
                        .report(&error, format!("Failed to connect to broker at {target}: {e}"));
                    return;
                }
            };
            // 0x437ef8..0x437f67。写失败仍会走到加锁并安装连接。
            let version = GraphwarEvent::VersionInfo(VersionInfoEvent {
                version: VERSION.to_owned(),
                system: DEFAULT_SYSTEM_NAME.to_owned(),
            });
            if let Err(e) = client.send_event(&version) {
                let _ = error.set(format!("Failed to send broker version: {e:?}"));
            }
            *connection.lock().unwrap() = Some(client);
        })?;
        drop(worker);
        Ok(())
    }

    /// 0x45871b / 0x489e50。锁内取走连接，房间表由调用方随处理器一起释放。
    pub fn stop(&mut self) {
        *self.connection.lock().unwrap() = None;
    }

    /// 0x458030 / 0x489b98。按房间地址查表，返回桶内的 GameInfo 引用。
    pub fn get_game_info(&self, addr: &SocketAddr) -> Option<&GameInfo> {
        self.rooms.get(addr)
    }

    /// 按房间地址查表并转换为 `LanVBoxCore` 消费的 [`RoomSnapshot`]。
    pub fn get_room_snapshot(&self, addr: &SocketAddr) -> Option<RoomSnapshot> {
        self.get_game_info(addr).map(RoomSnapshot::from)
    }

    /// 大厅按表内原始迭代顺序遍历全部房间。
    pub fn get_all_games(&self) -> impl Iterator<Item = (&SocketAddr, &GameInfo)> {
        self.rooms.iter()
    }

    /// 导出全部活跃房间快照列表（原始迭代顺序，无排序），直接对接
    /// `LanVBoxHost::broker_rooms`。
    pub fn get_games(&self) -> Vec<(SocketAddr, RoomSnapshot)> {
        self.rooms
            .iter()
            .map(|(addr, info)| (*addr, RoomSnapshot::from(info)))
            .collect()
    }

    /// 供单条文本夹具使用。实时路径直接交付帧层解出的 GraphwarEvent。
    pub fn apply_event(&mut self, text: &str) -> Option<Applied> {
        Some(self.apply(serde_json::from_str(text).ok()?))
    }

    fn apply(&mut self, event: GraphwarEvent) -> Applied {
        let address = match event {
            GraphwarEvent::GameInfo(event) => {
                let info = event.game_info;
                if info.game_state == GameState::Setup {
                    self.rooms.insert(info.address, info);
                    return Applied::Inserted;
                }
                info.address
            }
            GraphwarEvent::GameRemoved(event) => event.game_address,
            // Linux 0x458ce2..0x458cec 只接受 62 和 64，其他分支在原版 :129:22
            // 触发断言。外部输入在宿主边界报告，避免终止 Godot。
            _ => return Applied::Unexpected,
        };
        if self.rooms.remove(&address).is_some() {
            Applied::Removed
        } else {
            Applied::NotFound
        }
    }

    /// Linux 0x4589e1 / Android 0x48a150。取完这一批先释放连接锁，再更新房间表。
    pub fn process(&mut self) -> BrokerTickSummary {
        let events = {
            let mut connection = self.connection.lock().unwrap();
            let Some(client) = connection.as_mut() else {
                return BrokerTickSummary::default();
            };
            client.process()
        };
        self.process_events(events)
    }

    pub fn process_events(&mut self, events: Option<Vec<GraphwarEvent>>) -> BrokerTickSummary {
        let mut summary = BrokerTickSummary::default();
        let Some(events) = events else {
            self.stop();
            self.rooms.clear();
            summary.disconnected = true;
            return summary;
        };
        summary.frames_read = events.len();
        for event in events {
            match self.apply(event) {
                Applied::Inserted => summary.inserted += 1,
                Applied::Removed => summary.removed += 1,
                Applied::Unexpected => summary.unexpected += 1,
                Applied::NotFound => {}
            }
        }
        summary
    }

    /// 表里有多少条（大厅要显示的条数）。
    pub fn len(&self) -> usize {
        self.rooms.len()
    }

    /// 表是否为空。
    pub fn is_empty(&self) -> bool {
        self.rooms.is_empty()
    }
}

/// 按名字取 [`FUNCTIONS`] 的一行。
pub fn function_named(
    name: &str,
) -> Option<&'static (&'static str, u64, usize, Option<u64>, Option<usize>)> {
    FUNCTIONS.iter().find(|f| f.0 == name)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn addr(s: &str) -> SocketAddr {
        s.parse().unwrap()
    }

    fn info_event(address: &str) -> String {
        crate::_scaffold::broker::game_info_event(&GameInfo {
            room_name: "Room".into(),
            game_state: crate::graphwar_game_state_manager::GraphwarGameState::Setup,
            current_player_count: 1,
            address: address.parse().unwrap(),
            axis_mode: crate::graphwar_mode_manager::AxisMode::EveryUnit,
            function_mode: crate::graphwar_mode_manager::FunctionMode::NormalFunction,
            turn_mode: crate::graphwar_turn_manager::TurnMode::SequentialTurns,
            time_mode: crate::graphwar_mode_manager::TimeMode::Timer1m,
            locked: false,
        })
    }

    /// 夹具通过 Linux 0x437ce0 的真实解析路径生成，见 tools/broker_address_oracle.py。
    #[test]
    fn broker_address_selection_matches_linux_thread() {
        for line in include_str!("../re/fixtures/broker_address_truth.jsonl").lines() {
            let sample: serde_json::Value = serde_json::from_str(line).unwrap();
            let target = if let Some(direct) = sample["override"].as_str() {
                assert_eq!(sample["calls"], serde_json::json!(["connect"]));
                BrokerEndpoint::Direct(addr(direct)).resolve(&OnceLock::new())
            } else {
                assert_eq!(sample["url"], DEFAULT_BROKER_URL);
                if sample.get("error").is_some() {
                    assert!(!sample["calls"]
                        .as_array()
                        .unwrap()
                        .iter()
                        .any(|op| op == "connect"));
                    None
                } else {
                    parse_global_server_address(sample["body"].as_str().unwrap()).ok()
                }
            };
            assert_eq!(serde_json::json!(target), sample["target"], "{line}");
            if target.is_some() {
                assert_eq!(sample["seconds"], BROKER_CONNECT_TIMEOUT_SECS);
                assert_eq!(sample["nanos"], 0);
            }
        }
    }

    #[test]
    fn broker_failures_match_both_original_streams() {
        for line in include_str!("../re/fixtures/broker_output_truth.jsonl").lines() {
            let row: serde_json::Value = serde_json::from_str(line).unwrap();
            let sample = &row["case"];
            let target;
            let failure = match sample["error"].as_str() {
                Some("get") => BrokerFailure::Get,
                Some("text") => BrokerFailure::Text,
                None if sample["target"].is_string() => {
                    target = addr(sample["target"].as_str().unwrap());
                    BrokerFailure::Connect(&target)
                }
                None => BrokerFailure::Parse(sample["body"].as_str().unwrap()),
                Some(other) => panic!("unexpected phase {other}"),
            };
            let actual = failure.format_line("2026-01-01 00:00:00.123 UTC");
            assert_eq!(format!("{actual}\n"), row["line"]);
        }
    }

    #[test]
    fn handler_layout_and_table_match_both_originals() {
        assert_eq!(FUNCTIONS.len(), 6);
        assert_eq!(function_named("get_game_info").unwrap().3, Some(0x458030));
        assert_eq!(function_named("new").unwrap().3, Some(0x4585e0));
        assert_eq!(function_named("stop").unwrap().3, Some(0x4586d0));
        assert_eq!(function_named("start").unwrap().3, Some(0x4587f0));
        assert_eq!(function_named("process").unwrap().3, Some(0x4588d0));
        assert_eq!(BACKEND_OFFSET, 0x228);
        #[cfg(target_pointer_width = "64")]
        {
            use std::mem::{offset_of, size_of};
            type Handler = GraphwarServerBrokerHandler;
            assert_eq!(offset_of!(Handler, connection), 0);
            assert_eq!(offset_of!(Handler, rooms), 8);
            assert_eq!(size_of::<Handler>(), 56);
            assert_eq!(size_of::<Option<Handler>>(), 56);
            assert_eq!(size_of::<(SocketAddr, GameInfo)>(), BUCKET_STRIDE);
        }
    }

    #[test]
    fn backend_stop_releases_the_last_or_the_penultimate_reference() {
        use crate::graphwar_backend::GraphwarBackend;
        use serde_json::Value;
        let cases: Vec<Value> = include_str!("../re/fixtures/broker_lifetime_truth.jsonl")
            .lines()
            .map(|line| serde_json::from_str(line).unwrap())
            .collect();
        for pending in [true, false] {
            let mut b = GraphwarBackend::default();
            let mut handler = GraphwarServerBrokerHandler::new();
            let worker = Arc::clone(&handler.connection);
            let observer = Arc::downgrade(&worker);
            handler.apply_event(&info_event("[::1]:2"));
            handler.stop();
            assert_eq!(handler.len(), 1, "only the backend drops the map");
            b.broker = Some(handler);
            assert_eq!(cases[1]["spawn_refs"], observer.strong_count());
            assert!(!b.start_server_broker_handler_live(Some(addr("127.0.0.1:1"))));
            assert_eq!(cases[2]["installed"], b.live_broker_running());
            let worker = pending.then_some(worker);
            assert!(b.stop_server_broker_handler());
            assert!(!b.live_broker_running());
            assert_eq!(observer.strong_count(), usize::from(pending));
            if pending {
                assert_eq!(cases[3]["remaining"], observer.strong_count());
            } else {
                assert!(cases
                    .iter()
                    .any(|c| c["steps"] == serde_json::json!(["stop", "drop_slow"])));
            }
            drop(worker);
            assert!(observer.upgrade().is_none());
        }
    }

    #[test]
    fn original_tcp_batches_drive_the_live_decoder_and_table() {
        use crate::graphwar_stream_buffer::{GraphwarStreamBuffer, PeekRead};
        use std::collections::VecDeque;
        use std::io::{self, Read};

        #[derive(Default)]
        struct Feed {
            data: VecDeque<u8>,
            peeks: usize,
            eof: bool,
        }
        impl PeekRead for Feed {
            fn peek(&mut self, buf: &mut [u8]) -> io::Result<usize> {
                self.peeks += usize::from(buf.len() == 2);
                if self.data.is_empty() && !self.eof {
                    return Err(io::ErrorKind::WouldBlock.into());
                }
                let n = self.data.len().min(buf.len());
                buf[..n].copy_from_slice(&self.data.make_contiguous()[..n]);
                Ok(n)
            }

            fn read_exact(&mut self, buf: &mut [u8]) -> io::Result<()> {
                Read::read_exact(&mut self.data, buf)
            }
        }

        let mut client = ServerBrokerRequestConnectionClient {
            connected_at: std::time::Instant::now(),
            peer_addr: addr("192.0.2.44:8081"),
            buffer: GraphwarStreamBuffer::new(Feed::default()),
        };
        let mut handler = GraphwarServerBrokerHandler::new();
        let mut tail = Vec::new();
        for line in include_str!("../re/fixtures/broker_events_truth.jsonl").lines() {
            let r: serde_json::Value = serde_json::from_str(line).unwrap();
            let label = r["case"].as_str().unwrap();
            if r["drained"] == "skipped" {
                assert_eq!(handler.process(), BrokerTickSummary::default());
                continue;
            }
            let wire = &mut client.buffer.stream;
            wire.peeks = 0;
            wire.eof = r["eof"].as_bool().unwrap();
            for _ in 0..r["repeat"].as_u64().unwrap() {
                for text in r["frames"].as_array().unwrap() {
                    // 原版夹具也含无法解码的 JSON，直接重放输入字节。
                    let data = text.as_str().unwrap().as_bytes();
                    tail.extend_from_slice(&u16::try_from(data.len()).unwrap().to_be_bytes());
                    tail.extend_from_slice(data);
                }
            }
            wire.data
                .extend(tail.drain(..tail.len() - r["cut"].as_u64().unwrap() as usize));
            let events = client.process();
            assert_eq!(
                r["drained"],
                serde_json::json!(events.as_ref().map(Vec::len)),
                "{label}"
            );
            assert_eq!(r["peeks"], client.buffer.stream.peeks, "{label}");
            assert_eq!(r["remaining"], client.buffer.stream.data.len(), "{label}");
            let tick = handler.process_events(events);
            assert_eq!(r["closed"], tick.disconnected, "{label}");
            assert_eq!(r["unexpected"], tick.unexpected > 0, "{label}");
            let mut rooms: Vec<_> = handler.rooms.values().map(|info| &info.room_name).collect();
            rooms.sort();
            assert_eq!(r["rooms"], serde_json::json!(rooms), "{label}");
        }
    }

    #[test]
    fn room_table_is_keyed_by_the_room_address_not_the_sender() {
        let mut h = GraphwarServerBrokerHandler::new();
        assert_eq!(
            h.apply_event(&info_event("[::1]:35245")),
            Some(Applied::Inserted)
        );
        assert_eq!(h.len(), 1);
        assert_eq!(
            h.get_game_info(&addr("[::1]:35245")).unwrap().room_name,
            "Room"
        );
        // 同一房间地址再来一次 ⇒ 覆盖，条数不变
        assert_eq!(
            h.apply_event(&info_event("[::1]:35245")),
            Some(Applied::Inserted)
        );
        assert_eq!(h.len(), 1);
        // GameRemoved ⇒ 删
        assert_eq!(
            h.apply_event(&crate::_scaffold::broker::game_removed_event("[::1]:35245")),
            Some(Applied::Removed)
        );
        assert!(h.is_empty());
        // 删不存在的 ⇒ false
        assert_eq!(
            h.apply_event(&crate::_scaffold::broker::game_removed_event("[::1]:1")),
            Some(Applied::NotFound)
        );
    }

    #[test]
    fn unexpected_variants_are_distinct_from_invalid_addresses() {
        let mut h = GraphwarServerBrokerHandler::new();
        assert_eq!(
            h.apply_event(r#"{"TickRequest":{}}"#),
            Some(Applied::Unexpected)
        );
        assert_eq!(
            h.apply_event(&info_event("[::1]:1").replace("[::1]:1", "not-an-address")),
            None
        );
        assert!(h.is_empty());
    }

    #[test]
    fn trace_constants() {
        assert_eq!(LOC_STOP.1, 90);
        assert_eq!(LOC_PROCESS.1, 98);
        assert_eq!(LOC_THREAD_BODY.1, 60);
        assert_eq!(BUCKET_STRIDE, 0x68);
        assert!((TIME_PROBE_THRESHOLD_SECS - 0.005).abs() < 1e-12);
        assert_eq!(MODULE_PATH, "graphwarrust::graphwar_server_broker_handler");
        assert_eq!(TYPE_NAME, "GraphwarServerBrokerHandler");
    }
}
