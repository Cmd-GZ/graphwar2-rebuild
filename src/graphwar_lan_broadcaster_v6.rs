//! `graphwar_lan_broadcaster_v6`：局域网房间广播器 —— UDP / IPv6 组播 `ff02::1` /
//! 明文 JSON / **数据报分帧**，**同时**收别人的广播。
//!
//! 证据分级沿用仓库约定：**逐位验证** / **观测** / **推断** / **未知**。
//! 地址一律写 **vaddr**（Ghidra = vaddr + `0x100000`）。
//!
//! ## 1. 函数清单（arm64 `.symtab` 权威：模块 `graphwarrust::graphwar_lan_broadcaster_v6`）
//!
//! | 函数 | arm64 vaddr / 字节 | x86 vaddr / 字节 | 比 | 职责 | 等级 |
//! |---|---|---|---|---|---|
//! | `get_game_info` | `0x3ddce8` / 460  | `0x457110` / 418 | 0.909 | 按发送方地址查房间表 | **观测**（双端） |
//! | `set_room_info` | `0x3ddeb4` / 432  | `0x4572c0` / 448  | 1.037 | 写本机房间信息（含地址串） | **观测** |
//! | `new`           | `0x3de064` / 312  | `0x457480` / 384  | 1.231 | 解析组播地址、建表、起表 | **观测** |
//! | `start`         | `0x3de19c` / 372  | `0x457600` / 400  | 1.075 | bind `::` → join 组播 → 非阻塞 | **观测** |
//! | `process`       | `0x3de310` / 2040 | `0x457790` / 2208 | 1.082 | 收 → 过期清理 → 到点发 | **观测** |
//!
//! `new` 的尺寸比 1.231 略超 0.61–1.19 的闸，但 `fixtures/name_to_addr.tsv` 给了它
//! **唯一锚** `src/graphwar_lan_broadcaster_v6.rs:35:51`（两侧一对一），所以归属以锚为准，
//! 尺寸不参与判定。`get_game_info` 的地址来自 JoinButton 两端调用链：
//! `0x4f0212 → [0x9bbbc0] → 0x457110` 和 `0x449174 → 0x3ddce8`，见 `tools/room_lookup_oracle.py`。
//!
//! ## 2. 结构（字段偏移 **观测**：`new` 的写点 + `process`/`get_game_info` 的读点）
//!
//! | 偏移 | 类型 | 含义 | 证据 |
//! |---|---|---|---|
//! | `+0x00` | `u64` | 房间信息哨兵：`new` 写 `i64::MIN`，`process` 见到它就**不发**广播 | `0x3de130` / `0x3de7b0` |
//! | `+0x48` / `+0x50` | `Instant{secs,nanos}` | **上一次广播的时刻**（`new` 用 `Instant::now()` 初始化） | `0x3de134` / `0x3de7bc` |
//! | `+0x58` | `u16` | 目标 `SocketAddr` 的判别值（`new` 写 `1` = V6） | `0x3de104` |
//! | `+0x5c`..`+0x6c` | 16 B | 目标组播地址（来自 `ff02::1`） | `0x3de0fc` / `0x3de118` |
//! | `+0x6c`/`+0x70` | `u32`×2 | `flowinfo` / `scope_id`（都清 0） | `0x3de120` |
//! | `+0x74` | `u16` | 目标端口（`new` 的入参） | `0x3de128` |
//! | `+0x78` | `*mut u8` | 房间表 hashbrown 的 **ctrl 指针** | `0x3ddd18` |
//! | `+0x80` | `usize` | 房间表 `bucket_mask`（`get_game_info` 里 `and` 它取桶） | `0x3ddd3c` |
//! | `+0x88` | `usize` | `growth_left` | 清理循环 `0x3de76c` |
//! | `+0x90` | `usize` | **条目数**（`0` ⇒ `get_game_info` 直接返回 `None`） | `0x3ddce8` 首条指令 |
//! | `+0x98` | 16 B | `RandomState`（表的 hasher） | `0x3ddd00` `hash_one(&self+0x98,…)` |
//! | `+0xa8` | 16 B | `ff02::1` 的副本（join 用） | `0x3de0f8` |
//! | `+0xb8` | `i32` | UDP socket 的 fd；**`-1` = 还没 bind** | `0x3de0f0` / `0x3de38c` |
//! | `+0xbc` | `u16` | 同 `+0x74` 的端口副本（`start` 里 bind 用） | `0x3de10c` |
//!
//! 上表为 ELF。其结构总长 **`0xc0` = 192 字节**：`GraphwarBackend::start_lan_broadcaster` 把它整块
//! 拷进 `backend+0x110`，拷的就是 6 条 `ldp q/stp q` = `6×32`（`0x407258`…`0x407284`）。
//! Windows x64 的 `0x12eec3` 拷贝 200 B，`0x190d31/44/4b` 依次写
//! `+0xa8` 的 SOCKET、`+0xb0` 的组播地址、`+0xc0` 的端口。
//! 房间表桶步长 **`0x78` = 120 B**，与 `graphwar_lan_vbox` 记的常量一致（那是对同一张表的第二处观测）。
//!
//! ## 3. 直接复核
//!
//! [逐位] `tools/lan_lifetime_oracle.py` 对 Linux、Android 的输出逐项比较，
//! 包括 `set_room_info` 的九个入参、发送字节和每次 `get_game_info` 的桶内指针。
//! 用受控时钟和 UDP 调用返回值驱动原版入口。真实网卡的组播可达性不在该对拍内。
//!
//! [观测] `0x457865` / `0x3de3b8` 只收一包，缓冲 1000 字节。有效 UTF-8
//! 再按裸 GameInfo 解码，地址以发送方为准，只替换端口。原始发送地址作键，
//! 收到后先覆盖，再删去已满 10 秒的记录。收包错误中只有 WouldBlock 继续。
//! `0x457c30..0x457c65` 要求有本机房间且严格超过一秒，发向 `[ff02::1]:port`，
//! 没有长度前缀、换行或 NUL。即使发送失败也在 `0x457daa` 重新取时。
//!
//! [推断] `+0` 是 Option<GameInfo>，外层广播槽又复用 String 容量的空余编码。
//! `0x8000_0000_0000_0000` 表示还没设置房间，末位 1 表示整个槽为空。
//! [观测] 默认端口来自 RootNode，重写参数和验证命令见 docs/09-network.md。

use std::collections::HashMap;
use std::io;
use std::net::{IpAddr, Ipv6Addr, SocketAddr, SocketAddrV6, UdpSocket};
use std::time::{Duration, Instant};

pub use crate::_scaffold::lan_runtime::LanTickSummary;
use crate::graphwar_game_info::GameInfo;
use crate::graphwar_lan_vbox::RoomSnapshot;
use crate::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use crate::graphwar_turn_manager::TurnMode;
use crate::graphwar_game_state_manager::GraphwarGameState as GameState;

/// 原版 `GraphwarRootNode::init` 写入的默认 LAN 广播 UDP 端口。
///
/// 档位：**逐位**（Android 2.0.60 arm64 `GraphwarRootNode::init` 写入 `42968` 到
/// `GraphwarRootNode` 广播端口字段，并由所有 `start_lan_broadcaster` 调用点读出透传）。
pub const DEFAULT_BROADCAST_PORT: u16 = 42968;

/// 组播组地址字面量，**7 字节**。档位：**逐位**（arm64 `.rodata 0x19be2e` +
/// `mov w1,#7`；x86 `0x1c0f0d`）。
pub const GROUP_ADDR_V6: &str = "ff02::1";

/// `start` 里 bind 的本地地址字面量，**2 字节**。档位：**逐位**
/// （arm64 `.rodata`，`start` 的 `IpAddr::from_str`；x86 `0x1c0f14` 的 `::`）。
/// 绑 `::`（unspecified）才能收到组播。
pub const BIND_ADDR: &str = "::";

/// `set_room_info` 里拼进广播的**本机**地址字面量，**3 字节**。档位：**逐位**
/// （arm64 `0x3ddf08` `IpAddr::from_str`；x86 `0x1c0e35` `::1`）。
pub const LOCAL_ADDR: &str = "::1";

/// 收包缓冲大小 = `0x3e8`。档位：**逐位**（`0x3de398 mov w2,#0x3e8`）。
pub const RECV_BUF: usize = 1000;

/// 一条广播的存活时间（秒）：`secs >= 10` 即删。档位：**逐位**（`0x3de6e4 cmp x0,#0xa`）。
pub const ENTRY_TTL_SECS: u64 = 10;

/// 广播周期（秒）：`elapsed > 1s` 才发。档位：**逐位**
/// （`0x3de7c8`/`0x3de7cc`/`0x3de7d4` 三段比较合成 `> 1s`）。见模块文档 §3。
pub const BROADCAST_PERIOD_SECS: u64 = 1;

/// 房间表桶步长（字节）`0x78`。档位：**观测**（`0x3de6bc mov w9,#0x78`；
/// 与 `graphwar_lan_vbox` 的同一常量互相印证）。
pub const BUCKET_STRIDE: usize = 0x78;

/// 房间表 hashbrown 各字段的结构偏移。档位：**观测**（见模块文档 §2 表）。
pub const OFF_ROOMS: usize = 0x78;
/// 条目数偏移。
pub const OFF_ROOMS_LEN: usize = 0x90;
/// hasher 偏移。
pub const OFF_ROOMS_HASHER: usize = 0x98;

/// "socket 还没 bind" 的 fd 值。档位：**观测**（`0x3de0f0 str w8,#-1` / `0x3de384`）。
pub const FD_NONE: i32 = -1;

/// ELF 结构总长（`0xc0`）。档位：**观测**（6×32 字节整块拷贝，`0x407258`…`0x407284`）。
pub const STRUCT_SIZE: usize = 0xc0;

/// 模块容器 +0x128 的广播槽再加 +0x78。VBox 和 JoinButton 读同一张表。
pub const VBOX_ROOM_TABLE_OFF: usize = 0x1a0;

/// 广播内容与收到它的时刻。Mac 2.0.53 和 2.0.54 的 x86_64 迭代器符号给出类型名。
#[repr(C)]
#[derive(Debug, Clone, PartialEq)]
pub struct LanGameInfoInt {
    /// 广播里的 9 字段房间信息。
    pub info: GameInfo,
    /// 收到时刻（`process` 里 `Instant::now()`，清理时用来算年龄）。
    pub seen_at: Instant,
}

/// [观测] Linux 0x457480 / Android 0x3de064，64 位 Unix 上整个对象 192 字节。
/// 类型名依据用法推断。Windows 的 SOCKET 宽度与 Unix fd 不同。
#[repr(C)]
#[derive(Debug)]
pub struct GraphwarLanBroadcasterV6 {
    room_info: Option<GameInfo>,
    pub last_broadcast: Instant,
    pub group: SocketAddr,
    pub rooms: HashMap<SocketAddr, LanGameInfoInt>,
    #[cfg(windows)]
    socket: Option<UdpSocket>,
    multicast: Ipv6Addr,
    #[cfg(not(windows))]
    socket: Option<UdpSocket>,
    pub port: u16,
}

impl GraphwarLanBroadcasterV6 {
    pub fn new(port: u16) -> Self {
        let multicast = GROUP_ADDR_V6.parse().expect("ff02::1");
        Self {
            room_info: None,
            group: SocketAddr::V6(SocketAddrV6::new(multicast, port, 0, 0)),
            rooms: HashMap::new(),
            multicast,
            socket: None,
            port,
            last_broadcast: Instant::now(),
        }
    }

    /// 0x457696..0x457749 / 0x3de22c..0x3de2cc。先绑定再替换旧 socket。
    /// 加组失败仍设置非阻塞。错误只通过返回值报告给宿主。
    pub fn start(&mut self) -> io::Result<SocketAddr> {
        let addr = SocketAddr::new(BIND_ADDR.parse().expect("::"), self.port);
        self.bind(addr)
    }

    pub(crate) fn bind(&mut self, addr: SocketAddr) -> io::Result<SocketAddr> {
        let bound = UdpSocket::bind(addr);
        self.socket = None;
        self.socket = Some(bound?);
        let socket = self.socket.as_ref().unwrap();
        if addr.is_ipv6() {
            let _ = socket.join_multicast_v6(&self.multicast, 0);
        }
        let _ = socket.set_nonblocking(true);
        socket.local_addr()
    }

    pub fn local_addr(&self) -> Option<SocketAddr> {
        self.socket.as_ref()?.local_addr().ok()
    }

    pub fn is_live(&self) -> bool {
        self.socket.is_some()
    }

    pub fn clear_room_info(&mut self) {
        self.room_info = None;
    }

    pub fn has_room_info(&self) -> bool {
        self.room_info.is_some()
    }

    pub fn room_info(&self) -> Option<&GameInfo> {
        self.room_info.as_ref()
    }

    /// 0x4572c0 / 0x3ddeb4。第五个实参为游戏服务器端口，广播端口保持原值。
    #[allow(clippy::too_many_arguments)]
    pub fn set_room_info(
        &mut self,
        room_name: String,
        game_state: GameState,
        current_player_count: u32,
        port: u16,
        axis_mode: AxisMode,
        function_mode: FunctionMode,
        turn_mode: TurnMode,
        time_mode: TimeMode,
        locked: bool,
    ) {
        self.room_info = Some(GameInfo {
            room_name,
            game_state,
            current_player_count,
            address: local_broadcast_address(port),
            axis_mode,
            function_mode,
            turn_mode,
            time_mode,
            locked,
        });
    }

    pub fn broadcast_payload(&self) -> Option<String> {
        self.room_info.as_ref().map(GameInfo::to_json)
    }

    pub fn due_to_broadcast(&self, now: Instant) -> bool {
        now.duration_since(self.last_broadcast) > Duration::from_secs(BROADCAST_PERIOD_SECS)
    }

    pub(crate) fn expire(&mut self, now: impl Fn() -> Instant) -> usize {
        let before = self.rooms.len();
        self.rooms
            .retain(|_, r| now().duration_since(r.seen_at).as_secs() < ENTRY_TTL_SECS);
        before - self.rooms.len()
    }

    /// 0x457b65..0x457b78 只改端口。保留 IPv6 scope、flowinfo 和映射地址的原始族。
    pub(crate) fn receive(
        &mut self,
        from: SocketAddr,
        bytes: &[u8],
        now: impl Fn() -> Instant,
    ) -> bool {
        if bytes.len() > RECV_BUF {
            return false;
        }
        let Ok(text) = std::str::from_utf8(bytes) else {
            return false;
        };
        let Ok(mut info) = serde_json::from_str::<GameInfo>(text) else {
            return false;
        };
        let port = info.address.port();
        info.address = from;
        info.address.set_port(port);
        self.rooms.insert(
            from,
            LanGameInfoInt {
                info,
                seen_at: now(),
            },
        );
        true
    }

    /// Linux 0x457110 / Android 0x3ddce8。命中返回桶基址 +32。
    pub fn get_game_info(&self, from: &SocketAddr) -> Option<&GameInfo> {
        self.rooms.get(from).map(|r| &r.info)
    }

    pub fn get_room_snapshot(&self, from: &SocketAddr) -> Option<RoomSnapshot> {
        self.get_game_info(from).map(RoomSnapshot::from)
    }

    pub fn get_all_games(&self) -> impl Iterator<Item = (&SocketAddr, &GameInfo)> {
        self.rooms.iter().map(|(addr, room)| (addr, &room.info))
    }

    pub fn get_games(&self) -> Vec<(SocketAddr, RoomSnapshot)> {
        self.get_all_games()
            .map(|(addr, room)| (*addr, RoomSnapshot::from(room)))
            .collect()
    }

    /// PE 0x190e20。释放现有套接字，保留房间表、本地广播内容与时钟。
    pub fn stop(&mut self) {
        self.socket = None;
    }

    /// 0x457790 / 0x3de310。每帧一次 recv_from，再维护房间表并检查广播时钟。
    pub fn process(&mut self) -> LanTickSummary {
        self.process_with_clock(Instant::now)
    }

    pub(crate) fn process_with_clock(&mut self, now: impl Fn() -> Instant) -> LanTickSummary {
        self.process_io(now, UdpSocket::recv_from, |s, data, addr| {
            s.send_to(data, addr)
        })
    }

    fn process_io(
        &mut self,
        now: impl Fn() -> Instant,
        recv: impl FnOnce(&UdpSocket, &mut [u8]) -> io::Result<(usize, SocketAddr)>,
        send: impl FnOnce(&UdpSocket, &[u8], SocketAddr) -> io::Result<usize>,
    ) -> LanTickSummary {
        let mut summary = LanTickSummary::default();
        let Some(socket) = &self.socket else {
            return summary;
        };
        let mut buf = [0; RECV_BUF];
        match recv(socket, &mut buf) {
            Ok((n, from)) => summary.received = usize::from(self.receive(from, &buf[..n], &now)),
            Err(err) if err.kind() == io::ErrorKind::WouldBlock => {}
            Err(_) => {
                self.stop();
                summary.socket_closed_on_error = true;
                return summary;
            }
        }

        summary.expired = self.expire(&now);
        if let Some(info) = &self.room_info {
            if self.due_to_broadcast(now()) {
                let data = info.to_json();
                summary.broadcast_sent =
                    send(self.socket.as_ref().unwrap(), data.as_bytes(), self.group).is_ok();
                self.last_broadcast = now();
            }
        }
        summary
    }
}

pub fn local_broadcast_address(port: u16) -> SocketAddr {
    let ip: IpAddr = LOCAL_ADDR.parse().expect("::1 解析失败");
    SocketAddr::new(ip, port)
}

/// 广播目标是不是"组播 + 期望端口"（`start` 的 join 参数检查）。
pub fn is_group_target(addr: &SocketAddr, port: u16) -> bool {
    match addr {
        SocketAddr::V6(v6) => v6.ip().is_multicast() && v6.port() == port,
        SocketAddr::V4(_) => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn info(address: &str) -> GameInfo {
        GameInfo {
            room_name: "Graphwar Game".into(),
            game_state: crate::graphwar_game_state_manager::GraphwarGameState::Setup,
            current_player_count: 2,
            address: address.parse().unwrap(),
            axis_mode: crate::graphwar_mode_manager::AxisMode::EveryUnit,
            function_mode: crate::graphwar_mode_manager::FunctionMode::NormalFunction,
            turn_mode: crate::graphwar_turn_manager::TurnMode::SequentialTurns,
            time_mode: crate::graphwar_mode_manager::TimeMode::Timer1m,
            locked: false,
        }
    }

    fn addr(last: u8) -> SocketAddr {
        format!("127.0.0.1:3524{}", last).parse().unwrap()
    }

    #[test]
    fn group_and_bind_literals() {
        assert_eq!(GROUP_ADDR_V6, "ff02::1");
        assert_eq!(GROUP_ADDR_V6.len(), 7);
        assert_eq!(BIND_ADDR, "::");
        assert_eq!(LOCAL_ADDR, "::1");
        let b = GraphwarLanBroadcasterV6::new(55463);
        assert_eq!(b.group.port(), 55463);
        assert!(is_group_target(&b.group, 55463));
        assert!(!is_group_target(&b.group, 55464));
        assert!(!is_group_target(&addr(5), 55463));
    }

    #[test]
    fn broadcast_period_is_one_second() {
        let mut b = GraphwarLanBroadcasterV6::new(55463);
        let t0 = b.last_broadcast;
        b.publish(info("[::1]:35245"), 35245);
        assert!(!b.due_to_broadcast(t0));
        // 0.9 s：不发
        assert!(!b.due_to_broadcast(t0 + Duration::from_millis(900)));
        // 正好 1.0 s：**不发**（判据是 > 1s，不是 >=）
        assert!(!b.due_to_broadcast(t0 + Duration::from_secs(1)));
        // 1.001 s：发
        assert!(b.due_to_broadcast(t0 + Duration::from_millis(1001)));
        b.last_broadcast = t0 + Duration::from_millis(1001);
        assert!(!b.due_to_broadcast(t0 + Duration::from_millis(1001)));
    }

    #[test]
    fn stop_releases_only_the_bound_socket() {
        let mut b = GraphwarLanBroadcasterV6::new(0);
        let local = b.bind("127.0.0.1:0".parse().unwrap()).unwrap();
        let room = info("[::1]:9876");
        let t = b.last_broadcast;
        b.room_info = Some(room.clone());
        assert!(b.ingest(addr(1), room.to_json().as_bytes(), t));
        for _ in 0..2 {
            b.stop();
            assert!(!b.is_live());
            assert_eq!(b.room_info(), Some(&room));
            assert_eq!(b.last_broadcast, t);
            assert_eq!(b.rooms.len(), 1);
        }
        assert_eq!(b.bind(local).unwrap(), local);
    }

    #[test]
    fn entry_ttl_is_ten_seconds() {
        let t0 = Instant::now();
        let mut b = GraphwarLanBroadcasterV6::new(55463);
        assert!(b.ingest(addr(1), info("[::1]:1").to_json().as_bytes(), t0));
        assert_eq!(b.rooms.len(), 1);
        assert_eq!(b.expire_stale(t0 + Duration::from_secs(9)), 0);
        assert_eq!(b.rooms.len(), 1);
        assert_eq!(b.expire_stale(t0 + Duration::from_secs(10)), 1);
        assert!(b.rooms.is_empty());
    }

    #[test]
    fn dedup_is_by_sender_address() {
        let t0 = Instant::now();
        let mut b = GraphwarLanBroadcasterV6::new(55463);
        let mut a = info("[::1]:1");
        let mut c = info("[::1]:2");
        a.room_name = "A".into();
        c.room_name = "C".into();
        assert!(b.ingest(addr(1), a.to_json().as_bytes(), t0));
        assert!(b.ingest(addr(1), c.to_json().as_bytes(), t0));
        assert_eq!(b.rooms.len(), 1, "同一发送方覆盖，不新增");
        assert_eq!(b.get_game_info(&addr(1)).unwrap().room_name, "C");
        // 换个发送方、同样房名 ⇒ 两条
        assert!(b.ingest(addr(2), c.to_json().as_bytes(), t0));
        assert_eq!(b.rooms.len(), 2);
        assert!(b.get_game_info(&addr(3)).is_none());
    }

    #[test]
    fn broadcast_address_is_loopback_with_port() {
        assert_eq!(local_broadcast_address(35245).to_string(), "[::1]:35245");
        let mut b = GraphwarLanBroadcasterV6::new(55463);
        b.publish(info("127.0.0.1:1"), 35245);
        let payload = b.broadcast_payload().unwrap();
        assert!(payload.contains("\"address\":\"[::1]:35245\""), "{payload}");
        assert!(!payload.contains('\n'), "无换行");
    }

    #[test]
    fn inactive_socket_does_not_expire_or_publish() {
        let mut b = GraphwarLanBroadcasterV6::new(55463);
        let t0 = b.last_broadcast;
        b.publish(info("[::1]:0"), 35245);
        assert!(b.ingest(addr(1), info("[::1]:1").to_json().as_bytes(), t0));
        assert_eq!(
            b.process_at(t0 + Duration::from_secs(11)),
            LanTickSummary::default()
        );
        assert!(b.get_game_info(&addr(1)).is_some());
        assert_eq!(b.last_broadcast, t0);
    }

    #[cfg(all(target_pointer_width = "64", any(unix, windows)))]
    #[test]
    fn handler_and_room_layout_match_native_image() {
        use std::mem::{offset_of, size_of};
        type Lan = GraphwarLanBroadcasterV6;
        assert_eq!(size_of::<Option<GameInfo>>(), 0x48);
        let (size, multicast, socket, port) = if cfg!(windows) {
            (0xc8, 0xb0, 0xa8, 0xc0)
        } else {
            (STRUCT_SIZE, 0xa8, 0xb8, 0xbc)
        };
        assert_eq!(size_of::<Lan>(), size);
        assert_eq!(size_of::<Option<Lan>>(), size);
        assert_eq!(offset_of!(Lan, room_info), 0);
        assert_eq!(offset_of!(Lan, last_broadcast), 0x48);
        assert_eq!(offset_of!(Lan, group), 0x58);
        assert_eq!(offset_of!(Lan, rooms), OFF_ROOMS);
        assert_eq!(offset_of!(Lan, multicast), multicast);
        assert_eq!(offset_of!(Lan, socket), socket);
        assert_eq!(offset_of!(Lan, port), port);
        assert_eq!(size_of::<(SocketAddr, LanGameInfoInt)>(), BUCKET_STRIDE);
        assert_eq!(offset_of!(LanGameInfoInt, seen_at), 72);
    }

    /// Replay the two original ELFs' observations with synthetic UDP boundaries.
    /// Real loopback descriptors stand in for the recorded fds. Forced join and
    /// nonblocking failures are observations of the original, not local OS tests.
    #[test]
    fn lan_lifetime_matches_supplied_binaries() {
        use crate::graphwar_backend::GraphwarBackend;
        use serde_json::Value;
        use std::collections::VecDeque;

        fn socket(v: &Value) -> SocketAddr {
            let ip: IpAddr = v[0].as_str().unwrap().parse().unwrap();
            let port = v[1].as_u64().unwrap() as u16;
            match ip {
                IpAddr::V4(_) => SocketAddr::new(ip, port),
                IpAddr::V6(ip) => SocketAddr::V6(SocketAddrV6::new(
                    ip,
                    port,
                    v[2].as_u64().unwrap() as u32,
                    v[3].as_u64().unwrap() as u32,
                )),
            }
        }

        let mut backend = GraphwarBackend::default();
        let local = "127.0.0.1:0".parse::<SocketAddr>().unwrap();
        let occupied = UdpSocket::bind(local).unwrap();
        let mut packets = VecDeque::new();
        let origin = Instant::now();
        for (i, line) in include_str!("../re/fixtures/lan_lifetime_truth.jsonl")
            .lines()
            .enumerate()
        {
            let row: Value = serde_json::from_str(line).unwrap();
            let now = origin + Duration::from_nanos(row["at"].as_u64().unwrap());
            let fail = row["fail"].as_str();
            let steps = row["steps"].as_array().unwrap();
            let bind = if fail == Some("bind") {
                occupied.local_addr().unwrap()
            } else {
                local
            };
            for pair in row["push"].as_array().into_iter().flatten() {
                let hex = pair[1].as_str().unwrap();
                let data: Vec<_> = (0..hex.len())
                    .step_by(2)
                    .map(|i| u8::from_str_radix(&hex[i..i + 2], 16).unwrap())
                    .collect();
                packets.push_back((socket(&pair[0]), data));
            }
            match row["action"].as_str().unwrap() {
                "start" => {
                    let mut called = false;
                    let port = row["value"].as_u64().unwrap() as u16;
                    let _ = backend.install_lan(port, |lan| {
                        called = true;
                        lan.last_broadcast = now;
                        lan.bind(bind)
                    });
                    assert_eq!(called, steps.first().is_some_and(|s| s == "new"));
                }
                "rebind" => {
                    let result = backend.lan_broadcaster.as_mut().unwrap().bind(bind);
                    assert_eq!(result.is_err(), fail == Some("bind"));
                }
                "stop" => backend.stop_lan_broadcaster(),
                "set" => backend.lan_broadcaster.as_mut().unwrap().set_room_info(
                    row["value"].as_str().unwrap().to_owned(),
                    GameState::Setup,
                    2,
                    35245,
                    AxisMode::OnlyMain,
                    FunctionMode::NormalFunction,
                    TurnMode::SimultaneousTurns,
                    TimeMode::Timer2m,
                    true,
                ),
                "process" => {
                    let mut read = None;
                    let mut sent = None;
                    let tick = backend.lan_broadcaster.as_mut().unwrap().process_io(
                        || now,
                        |_, buf| {
                            read = Some(buf.len());
                            if let Some((from, data)) = packets.pop_front() {
                                buf[..data.len()].copy_from_slice(&data);
                                Ok((data.len(), from))
                            } else if fail == Some("recv") {
                                Err(io::ErrorKind::ConnectionReset.into())
                            } else {
                                Err(io::ErrorKind::WouldBlock.into())
                            }
                        },
                        |_, data, addr| {
                            sent = Some((addr, data.to_vec()));
                            if fail == Some("send") {
                                Err(io::ErrorKind::NetworkUnreachable.into())
                            } else {
                                Ok(data.len())
                            }
                        },
                    );
                    assert_eq!(
                        read,
                        steps
                            .iter()
                            .find(|s| s[0] == "recv")
                            .map(|s| s[2].as_u64().unwrap() as usize),
                        "step {i}"
                    );
                    assert_eq!(
                        sent,
                        steps
                            .iter()
                            .find(|s| s[0] == "send")
                            .map(|s| (socket(&s[2]), s[3].as_str().unwrap().as_bytes().to_vec())),
                        "step {i}"
                    );
                    assert_eq!(tick.broadcast_sent, sent.is_some() && fail != Some("send"));
                    assert_eq!(
                        tick.socket_closed_on_error,
                        steps.iter().any(|s| s[0] == "close")
                    );
                }
                action => panic!("unknown action {action}"),
            }
            assert_eq!(row["pending"], packets.len());
            let after = &row["after"];
            assert_eq!(
                backend.lan_broadcaster.is_none(),
                after.is_null(),
                "step {i}"
            );
            if let Some(lan) = &backend.lan_broadcaster {
                assert_eq!(lan.is_live(), after["fd"] != FD_NONE, "step {i}");
                assert_eq!(lan.group, socket(&after["target"]));
                assert_eq!(after["port"], lan.port);
                assert_eq!(
                    after["last"],
                    (lan.last_broadcast - origin).as_nanos() as u64
                );
                assert_eq!(after["room"], lan.has_room_info());
                let games = after["games"].as_array().unwrap();
                assert_eq!(lan.rooms.len(), games.len(), "step {i}");
                for room in games {
                    let key = socket(&room[0]);
                    let game = lan.get_game_info(&key).unwrap();
                    assert_eq!(room[1], game.room_name);
                    assert_eq!(game.address, socket(&room[2]));
                    assert_eq!(
                        room[3],
                        (lan.rooms[&key].seen_at - origin).as_nanos() as u64
                    );
                }
            }
        }
    }

    #[test]
    fn struct_layout_constants() {
        assert_eq!(STRUCT_SIZE, 0xc0);
        assert_eq!(BUCKET_STRIDE, 0x78);
        assert_eq!(OFF_ROOMS, 0x78);
        assert_eq!(OFF_ROOMS_LEN, 0x90);
        assert_eq!(OFF_ROOMS_HASHER, 0x98);
        assert_eq!(RECV_BUF, 1000);
        assert_eq!(FD_NONE, -1);
    }
}
