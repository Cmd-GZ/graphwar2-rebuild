//! `graphwar_server_broker_handler`：**Global 一路的房间表**——浏览大厅时连 broker、
//! 把 `GameInfo` 累积成表，供大厅读。
//!
//! 证据分级沿用仓库约定：**逐位验证** / **观测** / **推断** / **未知**。
//! 地址一律写 **vaddr**（Ghidra = vaddr + `0x100000`）。
//!
//! ## 1. 函数清单（arm64 `.symtab` 权威：`graphwarrust::graphwar_server_broker_handler`）
//!
//! | 函数 | arm64 vaddr / 字节 | x86 vaddr / 字节 | 比 | 职责 | 等级 |
//! |---|---|---|---|---|---|
//! | `get_game_info` | `0x489b98` / 460  | **无锚** | — | 按地址查表 | **观测**（arm64）+ **推断**（语义） |
//! | `new`           | `0x489d64` / 236  | **无锚** | — | 建表（`RandomState` + hashbrown） | **观测** |
//! | `stop`          | `0x489e50` / 344  | `0x4586d0` / 288  | 0.837 | 锁 + 取走连接 ⇒ 关流 | **观测**（唯一锚 `:90:52`） |
//! | `start`         | `0x489fa8` / 208  | `0x4587f0` / 224  | 1.077 | 起线程（**分离**，不 join） | **推断**（见 §1.1） |
//! | `process`       | `0x48a078` / 2088 | `0x4588d0` / 2560 | 1.226 | 驱动连接 + 维护房间表 | **观测**（4 个锚命中 3 个） |
//! | `start::{{closure}}`（线程体） | `0x48e130` / 1984 | `0x437ce0` / 1344 | 0.677 | 连 broker + 设非阻塞 + 写第一帧 | **观测**（两个文件的 `Location` 同时命中） |
//!
//! ### 1.1 `start` 的 x86 地址为什么是"推断"
//!
//! 它在 arm64 只有一个锚（`src/graphwar_server_broker_handler.rs` 的某一行），而那个锚在
//! x86 侧被 **6 个**函数共享（`fixtures/name_to_addr.tsv` 的候选：`0x4587f0`、`0x45a340`、
//! `0x479520`、`0x4c5fa0`、`0x6d6000`、`0x6de750`）⇒ 锚点法在此**不能判等**。判据换成两条：
//!
//! 1. **相邻性**：x86 侧 `stop`=`0x4586d0`、`process`=`0x4588d0` 都已由唯一锚钉死，
//!    而 `0x4587f0` 正好夹在两者之间；arm64 侧 `stop`/`start`/`process` 也是
//!    `0x489e50`/`0x489fa8`/`0x48a078` 连续三个符号；
//! 2. **尺寸比** 224/208 = 1.077（在闸内），其余 5 个候选的尺寸都对不上这个量级
//!    （336 / 544 / 3552 / 1408 / 320 / 2656）。
//!
//! ### 1.2 `new` / `get_game_info` 为什么**根本**没有 x86 地址
//!
//! 两者都**不引用任何 `src/*.rs` 的 `panic::Location`**（arm64 侧就是 0 个本模块锚），
//! 所以"两侧锚点 join"这条路走不通，而它们又都太短、太通用，没有可判等的字面量
//! ⇒ **不给地址**（这比给一个错地址好）。`new` 的 arm64 形状与
//! `GraphwarLanBroadcasterV6::new` **几乎逐条同构**（`__rust_no_alloc_shim` →
//! `__rust_alloc` → `thread_local::Storage::get` → 32 字节表常量 → `Instant::now`），
//! 那一条**推断**写在 §2 里。
//!
//! ## 2. 结构（**观测**：`new` 的写点 + `get_game_info`/`process` 的读点）
//!
//! | 偏移 | 类型 | 含义 | 证据 |
//! |---|---|---|---|
//! | `+0x00`.. | `HashMap<SocketAddr, GameInfo>` | 房间表（桶步长 `0x78`，与 LAN 那张同构） | `0x489d…` 的 32 字节常量 |
//! | 表内 | hasher | `RandomState`（`thread_local` 取种子） | `0x489dc0` `Storage::get` |
//! | 另一字段 | `Mutex<Option<ServerBrokerRequestConnectionClient>>` | 活着的 broker 连接 | `0x489f38 Mutex::lock_contended` + `drop_in_place<…MutexGuard<Option<…Client>>>` |
//!
//! `GraphwarBackend` 把这个对象整体放在 `+0x228`（`docs/09` §11.5），
//! 而 `start_server_broker_handler`（arm64 `0x4077bc`）的守卫是
//! `if backend+0x228 == 0 { 建 }`（`0x4077d0 cbz x8`）⇒ 那个槽**首个 8 字节为 0 = 没有**。
//! 与 LAN 侧那个"首字 `i64::MIN`"的哨兵**不是同一套编码**（这一点是**观测**，
//! 两处为什么不同 = **未知**）。
//!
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
//!                GameInfo | GameRemoved => rooms.remove(addr), _ => {} }
//! }
//! // TimeProbe::drop：耗时 > 5 ms 才打印（0.005 = 0x3f747ae147ae147b）
//! ```
//!
//! * `hashbrown::HashMap::insert` 与 `RawTable::remove_entry` **成对出现** ⇒ 表既增也删，
//!   与 `_scaffold::broker` 的 `GameInfo` / `GameRemoved` 两条事件一一对应
//!   （线上形状见 `docs/09` §4.2，非 Setup 的 GameInfo 也走删除分支）；
//! * `Instant::now` + `Instant::elapsed` + 常量 **`0.005`**（`0.179fa0`）⇒ `TimeProbe`
//!   的 5 ms 阈值：**这是原版留在里面的计时打印**，不是业务逻辑（**推断**：
//!   `TimeProbe` 是游戏自己的小类型，`drop_in_place<time_probe::TimeProbe>` 有符号）。
//!
//! ## 4. 与 LAN 那一路的分工（`docs/09` §11.5）
//!
//! | | LAN（`graphwar_lan_broadcaster_v6`） | Global（本模块） |
//! |---|---|---|
//! | 传输 | UDP + IPv6 组播 `ff02::1` | **TCP** + `u16` 大端帧（`graphwar_stream_buffer`） |
//! | 谁发 | 自己广播 | 连 **broker**，由它转发 |
//! | 表键 | **发送方** `SocketAddr`（广播里带 `address`） | **房间** `SocketAddr`（`GameInfo` 里带 `address`） |
//! | 过期 | 10 s（本地 TTL） | 非 Setup 的 `GameInfo` 或 `GameRemoved` 删除，断开清表。服务端 TTL **未知** |
//! | 线程 | 无（每帧跑在 `process` 里） | **有**：`start` 在分离线程中建连，写首帧后把连接交给 `process` |
//!
//! 两条路最终在 `IVBoxContainer::process`（`0x450c20`）里汇成同一张 9 字段表
//! （`docs/09` §10）。
//!
//! ## 5. 地址与线程生命周期
//!
//! * Linux `0x437cff` 在没有显式地址时调用 `0x4581d0`，读取目录、去掉首尾空白并解析
//!   `SocketAddr`。失败走 `0x43802a` 返回。显式地址直接跳到建连路径。见
//!   `tools/broker_address_oracle.py` 及 `docs/09-network.md` §4.2。
//! * `start` 放弃 `JoinHandle`（Android `0x48a020`）。连接线程写完首帧后安装共享连接并
//!   结束，后续读取由大厅线程的 `process` 驱动。服务端过期策略仍为**未知**。
//! * `get_game_info` 的表偏移与 LAN 同构属**推断**，依据为大小和查条目数的首条指令。

use std::collections::HashMap;
use std::net::SocketAddr;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use crate::graphwar_event::GraphwarEvent;
use crate::_scaffold::protocol::Broadcast;
use crate::graphwar_lan_vbox::RoomSnapshot;
use crate::server_broker_request_connection::{
    LiveTcpBrokerClient, CONNECT_TIMEOUT_SECS, VERSION,
};
use crate::turnstate::GameState;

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
    pub(crate) fn address(&self) -> Option<SocketAddr> {
        match self {
            Self::Direct(addr) => Some(*addr),
            #[cfg(feature = "gdext-bindings")]
            Self::Directory(_) => None,
        }
    }

    fn resolve(&self) -> Result<SocketAddr, String> {
        match self {
            Self::Direct(addr) => Ok(*addr),
            #[cfg(feature = "gdext-bindings")]
            Self::Directory(url) => get_global_server_address(url),
        }
    }
}

/// Linux 0x4581d0..0x458500，Android 0x48e178 / 0x48e258，Windows 0x180185135 / 0x180185254。
/// 无独立 Android 符号，名称据用途推断。在原版连接线程内先取文本，再解析整个 trim 后的值。
#[cfg(feature = "gdext-bindings")]
fn get_global_server_address(url: &str) -> Result<SocketAddr, String> {
    let text = reqwest::blocking::get(url)
        .and_then(reqwest::blocking::Response::text)
        .map_err(|e| format!("{} {e}", crate::graphwar_backend::MSG_NO_GLOBAL_ADDR))?;
    parse_global_server_address(&text)
}

#[cfg(any(feature = "gdext-bindings", test))]
fn parse_global_server_address(text: &str) -> Result<SocketAddr, String> {
    // 0x4583e5 -> 0x502700，0x4583f0 -> 0x92eaf0。格式错误不会转去连接本机。
    text.trim().parse().map_err(|e| format!("Failed to parse global server address: {e}."))
}

/// 模块路径（`.symtab` 的 mangled 前缀）。档位：**观测**。
pub const MODULE_PATH: &str = "graphwarrust::graphwar_server_broker_handler";

/// 类型名。档位：**观测**。
pub const TYPE_NAME: &str = "GraphwarServerBrokerHandler";

/// 在 `GraphwarBackend` 里的偏移（`Option<…>` 的那个槽）。档位：**观测**（`docs/09` §11.5）。
pub const BACKEND_OFFSET: usize = 0x228;

/// 房间表桶步长（与 LAN 那张表同构）。档位：**观测**（`0x78`，两处一致）。
pub const BUCKET_STRIDE: usize = 0x78;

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
/// `None` = **不给地址**（没有可判等的锚，见模块文档 §1.2），不是漏做。
pub const FUNCTIONS: &[(&str, u64, usize, Option<u64>, Option<usize>)] = &[
    ("get_game_info", 0x489b98, 460, None, None),
    ("new", 0x489d64, 236, None, None),
    ("stop", 0x489e50, 344, Some(0x4586d0), Some(288)),
    ("start", 0x489fa8, 208, Some(0x4587f0), Some(224)),
    ("process", 0x48a078, 2088, Some(0x4588d0), Some(2560)),
    ("start::{{closure}}", 0x48e130, 1984, Some(0x437ce0), Some(1344)),
];

/// 单次实时 [`GraphwarServerBrokerHandler::process_live`] 的执行摘要。
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct BrokerTickSummary {
    /// 本帧从非阻塞 TCP 连接读出的完整帧数。
    pub frames_read: usize,
    /// 本帧因 `GameInfo`（处于 `Setup` 状态）新增或更新的房间数。
    pub inserted: usize,
    /// 本帧因 `GameRemoved` 或非 `Setup` 的 `GameInfo` 从房间表移除的条数。
    pub removed: usize,
    /// 本帧收到的 `GameHeartbeat` 保活帧数。
    pub heartbeats: usize,
    /// 本帧是否检测到 broker 连接断开/出错并已按原版语义清空连接与房间表。
    pub disconnected: bool,
}

/// Global 一路的处理器（同时支持纯逻辑对拍与真实非阻塞 TCP broker 连接）。
///
/// 原版结构体为 `{ Arc<Mutex<Option<ServerBrokerRequestConnectionClient>>>, HashMap<SocketAddr, GameInfo> }`：
/// - `start_live(addr)` 在后台分离线程里以 60 秒超时连接 broker、设非阻塞、发送首帧
///   `{"VersionInfo":{"version":"2.0.60","system":"linux"}}`，并将活连接装入共享槽；
/// - `process_live()` 非阻塞榨取全部完整 `u16` 大端长度前缀 JSON 帧，维护房间表：
///   - `GameInfo` 且 `game_state == Setup`：按 `GameInfo.address` 插入/更新（**逐位**）；
///   - `GameInfo` 且 `game_state != Setup`：按 `GameInfo.address` 从大厅表移除（**逐位**）；
///   - `GameRemoved`：按 `game_address` 移除（**逐位**）；
///   - `GameHeartbeat`：计数保活且不 panic（**观测**：原版 broker 处理器未对心跳分支做写表）；
///   - 连接 EOF/错误：关闭连接并**清空房间表**（**逐位**）；
/// - `stop_live()` / `stop()` / `Drop`：置位取消标志并关闭已安装的 TCP 连接。
#[derive(Debug)]
pub struct GraphwarServerBrokerHandler {
    /// 房间表：键 = **房间地址**（`GameInfo.address` 解析出来的那个）。
    pub rooms: HashMap<SocketAddr, Broadcast>,
    /// 解析失败的地址串计数（原版会打日志；这里只记数，便于测试断言）。
    pub bad_address: usize,
    /// 活着的 broker 连接元数据（保留给纯模型接口与既有单测兼容）。
    pub conn: Option<BrokerConn>,
    /// 真实非阻塞 TCP 连接槽（对齐原版 `Arc<Mutex<Option<ServerBrokerRequestConnectionClient>>>`）。
    live_conn: Arc<Mutex<Option<LiveTcpBrokerClient>>>,
    /// 取消标志：调用 `stop`/`stop_live`/`Drop` 后，尚未完成的后台连接线程不会把陈旧连接装回槽内。
    cancelled: Arc<AtomicBool>,
    /// 显式地址覆盖。HTTP 返回的地址只属于当次连接。
    configured_addr: Option<SocketAddr>,
    /// 实时建连超时（默认 60 秒，测试中可调短以验证超时/重连）。
    connect_timeout: Duration,
    /// 最近一次后台建连或运行期错误（诊断用）。
    last_error: Arc<Mutex<Option<String>>>,
    /// 累计收到的 `GameHeartbeat` 帧数。
    heartbeats_received: u64,
    /// 累计检测到断线并清空房间表的次数。
    disconnects: u64,
}

impl Default for GraphwarServerBrokerHandler {
    fn default() -> Self {
        Self {
            rooms: HashMap::new(),
            bad_address: 0,
            conn: None,
            live_conn: Arc::new(Mutex::new(None)),
            cancelled: Arc::new(AtomicBool::new(true)),
            configured_addr: None,
            connect_timeout: Duration::from_secs(BROKER_CONNECT_TIMEOUT_SECS),
            last_error: Arc::new(Mutex::new(None)),
            heartbeats_received: 0,
            disconnects: 0,
        }
    }
}

impl Drop for GraphwarServerBrokerHandler {
    fn drop(&mut self) {
        self.cancelled.store(true, Ordering::Release);
        if let Ok(mut guard) = self.live_conn.lock() {
            if let Some(mut client) = guard.take() {
                client.shutdown();
            }
        }
    }
}

/// [`GraphwarServerBrokerHandler::apply_event`] 的结果。
///
/// 区分插入、移除、未命中与心跳保活：原版 `match` 消费 `GameInfo`（`Setup` 增/覆盖，非 `Setup` 删）
/// 与 `GameRemoved`（删），此处同时识别 `GameHeartbeat` 以便环回模拟 broker 发送保活帧时不出错。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Applied {
    /// `GameInfo`（`Setup` 状态）：插入或覆盖一间房。
    Inserted,
    /// `GameRemoved`（或非 `Setup` 的 `GameInfo`）且表里确实有这条。
    Removed,
    /// `GameRemoved`（或非 `Setup` 的 `GameInfo`）但这间房本来就不在表里。
    NotFound,
    /// `GameHeartbeat` 保活事件（不改动房间表，不 panic）。
    Heartbeat,
}

/// 一条 broker 连接的最小状态（原版的 `ServerBrokerRequestConnectionClient`）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BrokerConn {
    /// broker 地址。
    pub broker: SocketAddr,
    /// 是否已发过 `VersionInfo`（第一帧）。
    pub requested: bool,
    /// 线程是否**分离**（`JoinHandle` 立刻被 drop）。
    pub detached: bool,
}

impl GraphwarServerBrokerHandler {
    /// `new`（arm64 `0x489d64`）：建空表。
    ///
    /// 与 `GraphwarLanBroadcasterV6::new` 同构（`Storage::get` 取 `RandomState` 种子）⇒
    /// 本实现只需 `Default`。
    pub fn new() -> Self {
        Self::default()
    }

    /// 构造并预配置一个显式 broker 地址（供环回/本地 mock broker 测试使用，同时保留原版默认常量）。
    pub fn with_broker_addr(addr: SocketAddr) -> Self {
        let mut h = Self::new();
        h.configured_addr = Some(addr);
        h
    }

    /// 设置或清除显式 broker 地址覆盖。
    pub fn set_broker_addr(&mut self, addr: Option<SocketAddr>) {
        self.configured_addr = addr;
    }

    /// 当前配置的显式 broker 地址（`None` 表示未覆写，沿用默认发现 URL 常量）。
    pub fn broker_addr(&self) -> Option<SocketAddr> {
        self.configured_addr
    }

    /// 设置建连超时（默认 60 秒）。
    pub fn set_connect_timeout(&mut self, timeout: Duration) {
        self.connect_timeout = timeout;
    }

    /// 实时 TCP 连接是否已就绪。
    pub fn is_live_connected(&self) -> bool {
        self.live_conn
            .lock()
            .map(|guard| guard.is_some())
            .unwrap_or(false)
    }

    /// 最近一次后台建连或读流错误说明。
    pub fn last_error(&self) -> Option<String> {
        self.last_error
            .lock()
            .ok()
            .and_then(|guard| guard.clone())
    }

    /// 累计收到的 `GameHeartbeat` 帧数。
    pub fn heartbeats_received(&self) -> u64 {
        self.heartbeats_received
    }

    /// 累计检测到 broker 断线并清空房间表的次数。
    pub fn disconnects(&self) -> u64 {
        self.disconnects
    }

    /// `start`（arm64 `0x489fa8`）：起一条**分离**线程连 broker（纯模型状态入口）。
    ///
    /// 守卫在 `GraphwarBackend::start_server_broker_handler`（`0x4077d0 cbz x8`）——
    /// 槽里没有才建；这里用"已有连接就返回 `false`"表达同一语义。
    /// 需要真实非阻塞 TCP 连接时请调用 [`Self::start_live`]。
    pub fn start(&mut self, broker: SocketAddr) -> bool {
        if self.conn.is_some() || !self.cancelled.load(Ordering::Acquire) {
            return false;
        }
        self.configured_addr = Some(broker);
        self.conn = Some(BrokerConn {
            broker,
            requested: false,
            detached: true,
        });
        true
    }

    /// 纯 TCP 入口。没有预配置地址时保持离线。桌面端通过 start_endpoint 指明目录来源。
    pub fn start_live(&mut self, broker: Option<SocketAddr>) -> bool {
        let Some(addr) = broker.or(self.configured_addr) else {
            if let Ok(mut err) = self.last_error.lock() {
                *err = Some(format!("No explicit broker address configured ({DEFAULT_BROKER_URL})"));
            }
            return false;
        };
        self.start_endpoint(BrokerEndpoint::Direct(addr))
    }

    /// Linux 0x437cf4..0x437d4a。地址发现、TCP 建连和首帧发送都在同一个分离线程。
    pub(crate) fn start_endpoint(&mut self, endpoint: BrokerEndpoint) -> bool {
        if self.conn.is_some() || !self.cancelled.load(Ordering::Acquire) {
            return false;
        }

        self.configured_addr = endpoint.address();
        self.conn = self.configured_addr.map(|broker| BrokerConn {
            broker,
            requested: false,
            detached: true,
        });
        // 每一轮有独立的结果槽。离开大厅后回来的响应不能覆盖下一轮。
        self.cancelled = Arc::new(AtomicBool::new(false));
        self.live_conn = Arc::new(Mutex::new(None));
        self.last_error = Arc::new(Mutex::new(None));
        let cancelled = Arc::clone(&self.cancelled);
        let live_conn = Arc::clone(&self.live_conn);
        let last_error = Arc::clone(&self.last_error);
        let timeout = self.connect_timeout;
        let worker = std::thread::Builder::new()
            .name("gw2-broker-conn".to_string())
            .spawn(move || {
                let fail = |message: String| {
                    if let Ok(mut error) = last_error.lock() {
                        *error = Some(message);
                    }
                };
                if cancelled.load(Ordering::Acquire) {
                    return;
                }
                let target = match endpoint.resolve() {
                    Ok(addr) => addr,
                    Err(e) => return fail(e),
                };
                if cancelled.load(Ordering::Acquire) {
                    return;
                }
                let mut client = match LiveTcpBrokerClient::connect_timeout(target, timeout) {
                    Ok(c) => c,
                    Err(e) => return fail(format!("Failed to connect to broker at {target}: {e}")),
                };
                if cancelled.load(Ordering::Acquire) {
                    client.shutdown();
                    return;
                }
                if let Err(e) = client.send_version_info(VERSION, DEFAULT_SYSTEM_NAME) {
                    // 0x437f05..0x437f21 丢弃写入错误后仍装入连接槽。
                    fail(format!("Failed to send broker version: {e:?}"));
                }
                if let Ok(mut guard) = live_conn.lock() {
                    if !cancelled.load(Ordering::Acquire) {
                        *guard = Some(client);
                        return;
                    }
                }
                client.shutdown();
            });

        if let Err(e) = worker {
            self.stop();
            if let Ok(mut err) = self.last_error.lock() {
                *err = Some(format!("Failed to spawn broker thread: {e}"));
            }
            return false;
        }
        true
    }

    /// 断开并重新发起非阻塞 broker 连接（使用当前 `configured_addr`）。
    pub fn reconnect_live(&mut self) -> bool {
        let target = self.configured_addr;
        self.stop_live();
        self.start_live(target)
    }

    /// 线程体里发的第一帧（`{"VersionInfo":{…}}`），发完把 `requested` 置位。
    ///
    /// Linux 0x437ef8 的首帧发送见 docs/09-network.md §4.2。
    pub fn request(&mut self) -> Option<String> {
        let conn = self.conn.as_mut()?;
        if conn.requested {
            return None;
        }
        conn.requested = true;
        Some(crate::server_broker_request_connection::version_info_frame(
            VERSION,
            DEFAULT_SYSTEM_NAME,
        ))
    }

    /// `stop`（arm64 `0x489e50`）：锁住槽、把连接取走（`Drop` 即关流）。
    ///
    /// 复原端额外取消尚未交接的线程。阻塞请求仍可能等到自身返回或超时。
    pub fn stop(&mut self) -> bool {
        let started = !self.cancelled.swap(true, Ordering::AcqRel);
        let live_had = self
            .live_conn
            .lock()
            .ok()
            .and_then(|mut guard| {
                guard.take().map(|mut client| {
                    client.shutdown();
                })
            })
            .is_some();
        let meta_had = self.conn.take().is_some();
        live_had || meta_had || started
    }

    /// 停止实时 broker 连接并清空房间表（对应 `GraphwarBackend::stop_server_broker_handler`
    /// 关流 + 丢弃房间表的完整拆解）。
    pub fn stop_live(&mut self) -> bool {
        let had = self.stop();
        self.rooms.clear();
        had
    }

    /// `get_game_info`（arm64 `0x489b98`）：按**房间地址**查表。
    ///
    /// 与 LAN 那一路同形（首条指令查条目数）⇒ 空表 `None`。
    pub fn get_game_info(&self, addr: &SocketAddr) -> Option<&Broadcast> {
        self.rooms.get(addr)
    }

    /// 按房间地址查表并转换为 `LanVBoxCore` 消费的 [`RoomSnapshot`]。
    pub fn get_room_snapshot(&self, addr: &SocketAddr) -> Option<RoomSnapshot> {
        self.get_game_info(addr).map(RoomSnapshot::from)
    }

    /// 原版 `GraphwarServerBrokerHandler::get_all_games`：按表内原始迭代顺序遍历全部房间。
    pub fn get_all_games(&self) -> impl Iterator<Item = (&SocketAddr, &Broadcast)> {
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

    /// 处理一条 broker 推来的事件（`GameInfo` / `GameHeartbeat` / `GameRemoved`）。
    ///
    /// - `GameInfo` 且 `game_state == Setup`：按 `GameInfo.address` 插入/更新（**逐位**）；
    /// - `GameInfo` 且 `game_state != Setup`：按 `GameInfo.address` 从大厅表移除（**逐位**）；
    /// - `GameRemoved`：按 `game_address` 移除（**逐位**）；
    /// - `GameHeartbeat`：累加心跳计数并返回 `Some(Applied::Heartbeat)`（不改动房间表）。
    pub fn apply_event(&mut self, text: &str) -> Option<Applied> {
        let address = match serde_json::from_str::<GraphwarEvent>(text) {
            Ok(GraphwarEvent::GameInfo(event)) => {
                let info = event.game_info;
                if info.game_state == GameState::Setup {
                    self.rooms.insert(info.address, info);
                    return Some(Applied::Inserted);
                }
                info.address
            }
            Ok(GraphwarEvent::GameRemoved(event)) => event.game_address,
            Ok(GraphwarEvent::GameHeartbeat(_)) => {
                self.heartbeats_received += 1;
                return Some(Applied::Heartbeat);
            }
            Ok(_) => return None,
            Err(_) => {
                // Local diagnostic on rejected frames only. Invalid addresses
                // never become room entries, even temporarily.
                let data: serde_json::Value = serde_json::from_str(text).ok()?;
                let address = data["GameInfo"]["game_info"]["address"]
                    .as_str()
                    .or_else(|| data["GameRemoved"]["game_address"].as_str());
                if address.is_some_and(|s| s.parse::<SocketAddr>().is_err()) {
                    self.bad_address += 1;
                }
                return None;
            }
        };
        Some(if self.rooms.remove(&address).is_some() {
            Applied::Removed
        } else {
            Applied::NotFound
        })
    }

    /// `process`（arm64 `0x48a078`）的纯逻辑：把这一轮的事件全部吃进表。
    ///
    /// 返回 `(插入/覆盖数, 删除数)`。原版还会在这里驱动
    /// `ServerBrokerRequestConnectionClient::process` 拿事件——真实 TCP 轮询见 [`Self::process_live`]。
    pub fn process<'a, I>(&mut self, events: I) -> (usize, usize)
    where
        I: IntoIterator<Item = &'a str>,
    {
        let mut added = 0;
        let mut removed = 0;
        for text in events {
            match self.apply_event(text) {
                Some(Applied::Inserted) => added += 1,
                Some(Applied::Removed) => removed += 1,
                Some(Applied::NotFound) | Some(Applied::Heartbeat) | None => {}
            }
        }
        (added, removed)
    }

    /// 非阻塞轮询实时 TCP broker 连接并更新房间表（对齐三平台 `GraphwarServerBrokerHandler::process`）。
    ///
    /// 若底层连接返回 `None`（EOF 或非 `WouldBlock` 错误），严格按原版逻辑关闭连接并清空 `self.rooms`。
    pub fn process_live(&mut self) -> BrokerTickSummary {
        let mut summary = BrokerTickSummary::default();

        let poll_result = {
            let Ok(mut guard) = self.live_conn.lock() else {
                return summary;
            };
            if let Some(ref mut client) = *guard {
                let requested = client.requested();
                match client.process() {
                    Some(frames) => Some((frames, client.peer_addr(), requested)),
                    None => {
                        if let Some(mut dead) = guard.take() {
                            dead.shutdown();
                        }
                        self.cancelled.store(true, Ordering::Release);
                        self.conn = None;
                        self.rooms.clear();
                        self.disconnects += 1;
                        summary.disconnected = true;
                        return summary;
                    }
                }
            } else {
                None
            }
        };

        let Some((frames, broker, requested)) = poll_result else {
            return summary;
        };
        self.conn = Some(BrokerConn { broker, requested, detached: true });

        summary.frames_read = frames.len();
        for raw in frames {
            let Ok(text) = std::str::from_utf8(&raw) else {
                continue;
            };
            match self.apply_event(text) {
                Some(Applied::Inserted) => summary.inserted += 1,
                Some(Applied::Removed) => summary.removed += 1,
                Some(Applied::Heartbeat) => summary.heartbeats += 1,
                Some(Applied::NotFound) | None => {}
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

/// 判断一条 broker JSON 事件是否为 `{"GameHeartbeat":{...}}` 保活帧。
pub fn parse_game_heartbeat_event(text: &str) -> bool {
    matches!(serde_json::from_str(text), Ok(GraphwarEvent::GameHeartbeat(_)))
}

/// 按名字取 [`FUNCTIONS`] 的一行。
pub fn function_named(name: &str) -> Option<&'static (&'static str, u64, usize, Option<u64>, Option<usize>)> {
    FUNCTIONS.iter().find(|f| f.0 == name)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn addr(s: &str) -> SocketAddr {
        s.parse().unwrap()
    }

    fn info_event(address: &str) -> String {
        crate::_scaffold::broker::game_info_event(&Broadcast {
            room_name: "Room".into(),
            game_state: crate::turnstate::GameState::Setup,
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
        for line in include_str!("../fixtures/broker_address_truth.jsonl").lines() {
            let sample: serde_json::Value = serde_json::from_str(line).unwrap();
            let target = if let Some(direct) = sample["override"].as_str() {
                assert_eq!(sample["calls"], serde_json::json!(["connect"]));
                BrokerEndpoint::Direct(addr(direct)).resolve().ok()
            } else {
                assert_eq!(sample["url"], DEFAULT_BROKER_URL);
                if sample.get("error").is_some() {
                    assert!(!sample["calls"].as_array().unwrap().iter().any(|op| op == "connect"));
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
    fn six_entries_and_two_without_x86_address() {
        assert_eq!(FUNCTIONS.len(), 6);
        assert!(function_named("get_game_info").unwrap().3.is_none());
        assert!(function_named("new").unwrap().3.is_none());
        assert_eq!(function_named("stop").unwrap().3, Some(0x4586d0));
        assert_eq!(function_named("process").unwrap().3, Some(0x4588d0));
        // 尺寸比闸：`process` 是**已记录的例外**（1.226，靠 4 个锚里命中 3 个判等，
        // 见模块文档 §1 的表注）；其余三行必须在闸内。
        for (n, _a, asz, _x, xsz) in FUNCTIONS {
            if let Some(xsz) = xsz {
                let r = *xsz as f64 / *asz as f64;
                if *n == "process" {
                    assert!((1.19..1.30).contains(&r), "{n} 超闸 {r}（已记录）");
                } else {
                    assert!((0.61..=1.19).contains(&r), "{n} ratio={r}");
                }
            }
        }
        assert_eq!(BACKEND_OFFSET, 0x228);
    }

    #[test]
    fn start_is_idempotent_and_detached() {
        let mut h = GraphwarServerBrokerHandler::new();
        assert!(h.start(addr("127.0.0.1:42970")));
        assert!(!h.start(addr("127.0.0.1:42970")), "槽里已有 ⇒ 不重建");
        assert!(h.conn.as_ref().unwrap().detached, "JoinHandle 一拿到就 drop");
        // 第一帧只发一次
        let first = h.request().unwrap();
        assert!(first.starts_with("{\"VersionInfo\":{"));
        assert!(h.request().is_none());
        assert_eq!(h.conn.as_ref().unwrap().requested, true);
    }

    #[test]
    fn stop_takes_the_connection_out() {
        let mut h = GraphwarServerBrokerHandler::new();
        assert!(!h.stop(), "本来就没有");
        h.start(addr("127.0.0.1:42970"));
        assert!(h.stop());
        assert!(h.conn.is_none());
        // 停了还能再起（原版 stop 只 take，不置"永久关闭"位）
        assert!(h.start(addr("127.0.0.1:42970")));
    }

    #[test]
    fn room_table_is_keyed_by_the_room_address_not_the_sender() {
        let mut h = GraphwarServerBrokerHandler::new();
        assert_eq!(h.apply_event(&info_event("[::1]:35245")), Some(Applied::Inserted));
        assert_eq!(h.len(), 1);
        assert_eq!(
            h.get_game_info(&addr("[::1]:35245")).unwrap().room_name,
            "Room"
        );
        // 同一房间地址再来一次 ⇒ 覆盖，条数不变
        assert_eq!(h.apply_event(&info_event("[::1]:35245")), Some(Applied::Inserted));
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
    fn unrelated_events_are_ignored_and_bad_addresses_counted() {
        let mut h = GraphwarServerBrokerHandler::new();
        assert_eq!(h.apply_event("{\"TickRequest\":{}}"), None);
        assert_eq!(h.apply_event(&info_event("[::1]:1").replace("[::1]:1", "not-an-address")), None);
        assert_eq!(h.bad_address, 1);
        assert!(h.is_empty());
        assert_eq!(h.process(["{\"TickRequest\":{}}"].into_iter()), (0, 0));
    }

    #[test]
    fn process_counts_inserts_and_removes() {
        let mut h = GraphwarServerBrokerHandler::new();
        let evs = vec![
            info_event("[::1]:1"),
            info_event("[::1]:2"),
            crate::_scaffold::broker::game_removed_event("[::1]:1"),
        ];
        assert_eq!(h.process(evs.iter().map(|s| s.as_str())), (2, 1));
        assert_eq!(h.len(), 1);
        assert!(h.get_game_info(&addr("[::1]:2")).is_some());
    }

    #[test]
    fn trace_constants() {
        assert_eq!(LOC_STOP.1, 90);
        assert_eq!(LOC_PROCESS.1, 98);
        assert_eq!(LOC_THREAD_BODY.1, 60);
        assert_eq!(BUCKET_STRIDE, 0x78);
        assert!((TIME_PROBE_THRESHOLD_SECS - 0.005).abs() < 1e-12);
        assert_eq!(MODULE_PATH, "graphwarrust::graphwar_server_broker_handler");
        assert_eq!(TYPE_NAME, "GraphwarServerBrokerHandler");
    }
}
