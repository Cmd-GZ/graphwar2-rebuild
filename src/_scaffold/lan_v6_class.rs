//! **不是原版的东西**：把已经是复原实现的 **LAN 广播器流程**接给 GDScript 的 socket 层。
//!
//! # 为什么会有这一份（T67 / `docs/06` §118 / `docs/06` §90 C 档第 6 段）
//!
//! `client/src/net/discovery.gd`（改前 215 行）是"**监听方**"：UDP 收包 → 解析 9 字段
//! `GameInfo` → 按房间去重 → TTL 过期 → 给界面一行一条。其中"解析/去重/TTL"这三件
//! 在 Rust 侧**早就复原了**（`src/graphwar_lan_broadcaster_v6.rs` 的
//! `ingest` / `expire_stale` / `due_to_broadcast` / `process`，都是原版
//! `GraphwarLanBroadcasterV6` 的同名方法），`.gd` 里那一份是**第二份实现**。
//!
//! 本类只做**接线**：把"收 → 过期 → 到点发"这条流程交给 Rust 的
//! [`GraphwarLanBroadcasterV6`](crate::graphwar_lan_broadcaster_v6::GraphwarLanBroadcasterV6)，
//! GDScript 只留**引擎侧**那部分（`PacketPeerUDP` 的 bind / `get_packet` / 信号）。
//!
//! # 原版里没有这个类
//!
//! 原版 `libgraphwarrust.so` 里没有 `GwLanV6`：`GraphwarLanBroadcasterV6` 自己持有
//! `socket2` 的 UDP socket（字段 `+0xb8` = fd），收包就在它的 `process` 里。
//! Windows Godot sockets discard IPv6 scope IDs on send/receive. This scaffold
//! now owns the scoped native UDP transport as well; the original pure model
//! still owns parsing, sender keys, TTL and the broadcast time gate.
//!
//! # 键是谁（这是改前的一个**语义错**）
//!
//! 房间表的键是**发送方 `SocketAddr`**（原版 `0x3de638 insert`，模块文档 §3.2），
//! **不是**报文里的 `address` 字段。`.gd` 改前用 `String(info["address"])` 当键 ⇒
//! 两个不同 host 广播同一个 `address` 时原版是**两行**、我方合成一行。
//! 本类的 `ingest(from, …)` 就是按发送方地址入表。
//!
//! # 接口（`client/src/net/discovery.gd` 用）
//!
//! ```gdscript
//! var v6 := GwLanV6.new()
//! v6.start(42968)                                  # 记 bind（真 socket 在 .gd）
//! v6.ingest("127.0.0.1:5353", bytes, now_ms)       # 收一条（返回是否入表）
//! v6.expire_stale(now_ms)                          # TTL 10 s，返回删掉几条
//! v6.due_to_broadcast(now_ms)                      # 周期 1 s 的闸
//! v6.rooms()                                       # 按发送方地址排序的行
//! v6.set_room_info(...) / v6.broadcast_payload()   # 本机房间 → 广播负载
//! v6.provenance()                                  # 出处/证据（自检与文档复核）
//! ```
//!
//! `now_ms` 是**调用方推进的毫秒时钟**（`.gd` 的 `_clock_ms`，由 `poll(delta_ms)` 累加，
//! 不读墙钟）—— 这样自检与截图基准可复现。本类把它映射到 `Instant`（`t0 + now_ms`）。

use std::io;
use std::net::{IpAddr, Ipv6Addr, SocketAddr, SocketAddrV6, UdpSocket};
use socket2::{Domain, Protocol, Socket, Type};
use std::str::FromStr;
use std::time::{Duration, Instant};

use godot::classes::RefCounted;
use godot::prelude::*;

use crate::_scaffold::protocol::Broadcast;
use crate::graphwar_lan_broadcaster_v6 as lan;

/// LAN 房间表的**流程出口**（scaffold；原版没有这个类，见模块文档）。
#[derive(GodotClass)]
#[class(base = RefCounted)]
pub struct GwLanV6 {
    base: Base<RefCounted>,
    inner: lan::GraphwarLanBroadcasterV6,
    /// `now_ms` 的零点（`init` 时的 `Instant`）。
    t0: Instant,
    /// 收进来多少条（诊断口；`ingest` 成功后 +1）。
    ingests: i64,
    /// 过期删掉多少条（诊断口）。
    expired_total: i64,
    // Engine IP_Address drops IPv6 scope IDs on Windows. Keep scoped socket I/O
    // here, while the original pure model still owns the table and time gates.
    socket: Option<UdpSocket>,
    multicast_targets: Vec<SocketAddrV6>,
    socket_error: String,
}

#[godot_api]
impl IRefCounted for GwLanV6 {
    fn init(base: Base<RefCounted>) -> Self {
        Self {
            base,
            // 端口 0 = 还没 bind（与原版 fd = -1 同义）；真端口由 `start()` 写。
            inner: lan::GraphwarLanBroadcasterV6::new(0),
            t0: Instant::now(),
            ingests: 0,
            expired_total: 0,
            socket: None,
            multicast_targets: Vec::new(),
            socket_error: String::new(),
        }
    }
}

/// `now_ms` → `Instant`（`t0 + ms`；负数/溢出一律夹到 `t0`）。
fn at(t0: Instant, now_ms: i64) -> Instant {
    let ms = now_ms.max(0) as u64;
    t0.checked_add(Duration::from_millis(ms)).unwrap_or(t0)
}

/// `"ip:port"` / `"1.2.3.4:9"` / `"[::1]:9"` / `"::1:9"` → `SocketAddr`。
///
/// Godot 的 `PacketPeerUDP.get_packet_ip()` 对 IPv6 给不带方括号的原文（`::1`），
/// 直接拼 `":port"` 会得到 `::1:9` —— 也在这里收。
fn parse_peer(s: &str) -> Option<SocketAddr> {
    let t = s.trim();
    if let Ok(a) = SocketAddr::from_str(t) {
        return Some(a);
    }
    // 不带方括号的 IPv6：`::1` + `:9` → 拆最后一节端口，主机部分补方括号。
    let (host, port) = t.rsplit_once(':')?;
    let port: u16 = port.parse().ok()?;
    let host = host.trim_start_matches('[').trim_end_matches(']');
    let ip: IpAddr = IpAddr::from_str(host).ok()?;
    Some(SocketAddr::new(ip, port))
}

/// The actual recovered enum includes TimerInf, which the former inferred
/// Timer<digits><s|m> guard rejected despite valid serde parsing.
fn is_known_time_mode(s: &str) -> bool {
    crate::graphwar_mode_manager::TimeMode::from_str(s).is_some()
}

/// 一条 `Broadcast` → GDScript 字典（**键名与改前 `.gd` 的行逐字一致**，调用方零改动）。
fn row_dict(from: &SocketAddr, info: &Broadcast, now_ms: i64, seen_ms: i64) -> VarDictionary {
    let mut d = VarDictionary::new();
    let from_s = from.to_string();
    d.set("from", &GString::from(from_s.as_str()));
    d.set("room_name", &GString::from(info.room_name.as_str()));
    d.set("game_state", &GString::from(info.game_state.as_str()));
    d.set("current_player_count", info.current_player_count);
    d.set("address", &GString::from(info.address.as_str()));
    d.set("axis_mode", &GString::from(info.axis_mode.as_str()));
    d.set("function_mode", &GString::from(info.function_mode.as_str()));
    d.set("turn_mode", &GString::from(info.turn_mode.as_str()));
    d.set("time_mode", &GString::from(info.time_mode.as_str()));
    d.set("locked", info.locked);
    // 改前 `.gd` 的行有 `last_seen_ms`（TTL 判据的输入）。现在 TTL 在 Rust 里算，
    // 但界面/自检还在读这个键，所以照旧给：`last_seen_ms` = 入表时刻，`age_ms` = 现在多老。
    d.set("last_seen_ms", seen_ms);
    d.set("age_ms", now_ms.saturating_sub(seen_ms));
    d
}

impl GwLanV6 {
    fn receive_room(&mut self, from: SocketAddr, raw: &[u8], now_ms: i64) -> bool {
        let Ok(text) = std::str::from_utf8(raw) else { return false; };
        let Some(info) = Broadcast::parse(text.trim()) else { return false; };
        let Ok(advertised) = info.address.parse::<SocketAddr>() else { return false; };
        if !self.inner.ingest(from, raw, at(self.t0, now_ms)) { return false; }
        // Original Windows process VA 0x1801913d6..0x18019143c copies the
        // sender IP/scope into GameInfo.address and substitutes the payload port.
        let mut join_addr = from;
        join_addr.set_port(advertised.port());
        self.inner.rooms.get_mut(&from).unwrap().info.address = join_addr.to_string();
        self.ingests += 1;
        true
    }
}

#[godot_api]
impl GwLanV6 {
    /// Real scoped IPv6 multicast transport. socket2 is already used by the host
    /// listener; no extra dependency or change to the original pure model.
    #[func]
    fn open_socket(&mut self, port: i64, interfaces: PackedInt32Array) -> VarDictionary {
        self.socket = None;
        self.inner.bound_port = None;
        self.multicast_targets.clear();
        self.socket_error.clear();
        let opened = (|| -> io::Result<(UdpSocket, Vec<SocketAddrV6>)> {
            let port = u16::try_from(port).map_err(|_| io::Error::new(io::ErrorKind::InvalidInput, "invalid LAN port"))?;
            let sock = Socket::new(Domain::IPV6, Type::DGRAM, Some(Protocol::UDP))?;
            sock.set_only_v6(false)?;
            sock.set_reuse_address(true)?;
            sock.bind(&SocketAddr::V6(SocketAddrV6::new(Ipv6Addr::UNSPECIFIED, port, 0, 0)).into())?;
            sock.set_nonblocking(true)?;
            sock.set_multicast_loop_v6(true)?;
            let socket: UdpSocket = sock.into();
            let actual_port = socket.local_addr()?.port();
            let group: Ipv6Addr = lan::GROUP_ADDR_V6.parse().unwrap();
            let mut targets = Vec::new();
            for index in interfaces.as_slice().iter().copied().filter(|i| *i > 0) {
                if socket.join_multicast_v6(&group, index as u32).is_ok() {
                    targets.push(SocketAddrV6::new(group, actual_port, 0, index as u32));
                }
            }
            if targets.is_empty() {
                return Err(io::Error::new(io::ErrorKind::AddrNotAvailable, "no IPv6 interface could join ff02::1"));
            }
            Ok((socket, targets))
        })();
        let mut out = VarDictionary::new();
        match opened {
            Ok((socket, targets)) => {
                let port = socket.local_addr().unwrap().port();
                self.inner.bound_port = Some(port);
                self.multicast_targets = targets;
                out.set("ok", true);
                out.set("port", port as i64);
                out.set("interfaces", self.multicast_targets.len() as i64);
                self.socket = Some(socket);
            }
            Err(e) => { self.socket_error = e.to_string(); out.set("ok", false); }
        }
        out.set("error", &GString::from(self.socket_error.as_str()));
        out
    }

    #[func]
    fn receive_packets(&mut self, now_ms: i64) -> i64 {
        let mut count = 0;
        let mut buf = [0u8; lan::RECV_BUF + 1];
        loop {
            let Some(socket) = self.socket.as_ref() else { break; };
            match socket.recv_from(&mut buf) {
                Ok((n, from)) => {
                    count += 1;
                    let from = match from {
                        SocketAddr::V6(v6) => v6.ip().to_ipv4_mapped()
                            .map(|v4| SocketAddr::new(v4.into(), v6.port())).unwrap_or(from),
                        _ => from,
                    };
                    self.receive_room(from, &buf[..n], now_ms);
                }
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => break,
                Err(e) => { self.socket_error = e.to_string(); break; }
            }
        }
        count
    }

    /// Send one datagram on every joined interface, preserving its scope ID.
    #[func]
    fn send_broadcast(&mut self) -> i64 {
        let Some(socket) = self.socket.as_ref() else { return 0; };
        let Some(payload) = self.inner.broadcast_payload() else { return 0; };
        let mut sent = 0;
        let mut error = String::new();
        for target in &self.multicast_targets {
            match socket.send_to(payload.as_bytes(), target) {
                Ok(_) => sent += 1,
                Err(e) => error = e.to_string(),
            }
        }
        self.socket_error = if sent > 0 { String::new() } else { error };
        sent
    }

    #[func]
    fn socket_error(&self) -> GString { GString::from(self.socket_error.as_str()) }

    #[func]
    fn clear_room_info(&mut self) {
        self.inner.room_info = None;
        self.inner.last_broadcast = None;
    }

    /// 记一次 bind（真 socket 在 `.gd` 建；这一步只复现原版 `start` 的状态迁移）。
    ///
    /// 返回 `true` = 从"没 bind"变成"bind 了"（第二次调用 no-op，与原版 `start` 一致）。
    #[func]
    fn start(&mut self, port: i64) -> bool {
        let p = u16::try_from(port.max(0)).unwrap_or(0);
        self.inner.start(p)
    }

    /// 收下 bind 状态（等价于 `stop()`：原版在这一层没有 stop，socket 关掉即结束）。
    #[func]
    fn stop(&mut self) {
        self.inner.rooms.clear();
        self.inner.bound_port = None;
        self.inner.last_broadcast = None;
        self.inner.room_info = None;
        self.socket = None;
        self.multicast_targets.clear();
    }

    /// 端口冲突时也要能"假装没 bind"（`.gd` 的 bind 失败分支用）。
    #[func]
    fn clear_bind(&mut self) {
        self.inner.bound_port = None;
    }

    /// bind 过没有（`false` ⇒ 原版 `fd == -1`）。
    #[func]
    fn is_bound(&self) -> bool {
        self.inner.bound_port.is_some()
    }

    /// 收一条广播（原版 `process` 的收包段 = `0x3de5xx` 一组 + `insert` `0x3de638`）。
    ///
    /// * `from` —— **发送方地址** `"ip:port"`（Godot 的 `get_packet_ip()` + `get_packet_port()`）；
    /// * `bytes` —— 数据报原文（一条，不需要换行）；
    /// * `now_ms` —— 调用方的毫秒时钟（入表时刻）。
    ///
    /// 返回 `true` = 解析成功并写入/覆盖了表。
    #[func]
    fn ingest(&mut self, from: GString, bytes: PackedByteArray, now_ms: i64) -> bool {
        let Some(addr) = parse_peer(&from.to_string()) else {
            return false;
        };
        self.receive_room(addr, bytes.as_slice(), now_ms)
    }

    /// TTL 过期清理（原版 `0x3de654`…`0x3de7a0`；判据 `secs >= 10`，`0x3de6e4 cmp x0,#0xa`）。
    ///
    /// 返回删掉的条数。
    #[func]
    fn expire_stale(&mut self, now_ms: i64) -> i64 {
        let t = at(self.t0, now_ms);
        let n = self.inner.expire_stale(t) as i64;
        self.expired_total += n;
        n
    }

    /// 这一帧该不该广播（原版时间闸 `elapsed > 1 s`，`0x3de7c8`–`0x3de7d4`）。
    #[func]
    fn due_to_broadcast(&mut self, now_ms: i64) -> bool {
        let t = at(self.t0, now_ms);
        self.inner.due_to_broadcast(t)
    }

    /// 当前房间表（**按发送方地址排序** —— 顺序只为可复现；原版 `HashMap` 迭代序未知）。
    #[func]
    fn rooms(&self, now_ms: i64) -> VarArray {
        let now = at(self.t0, now_ms);
        let t0 = self.t0;
        let mut keys: Vec<&SocketAddr> = self.inner.rooms.keys().collect();
        keys.sort_by_key(|a| a.to_string());
        let mut out = VarArray::new();
        for k in keys {
            let room = &self.inner.rooms[k];
            // seen_at → now_ms 口径的毫秒（两个 Instant 相减，不读墙钟）
            let seen_ms = room
                .seen_at
                .checked_duration_since(t0)
                .map(|d| d.as_millis() as i64)
                .unwrap_or(0);
            out.push(&row_dict(k, &room.info, now_ms, seen_ms));
        }
        let _ = now;
        out
    }

    /// 房间表条数（原版 `+0x90`，`get_game_info` 的首条读点）。
    #[func]
    fn room_count(&self) -> i64 {
        self.inner.rooms.len() as i64
    }

    /// 按**发送方地址**查一条（原版 `get_game_info` `0x3ddce8`）。
    #[func]
    fn get_game_info(&self, from: GString, now_ms: i64) -> VarDictionary {
        let Some(addr) = parse_peer(&from.to_string()) else {
            return VarDictionary::new();
        };
        let t0 = self.t0;
        match self.inner.rooms.get(&addr) {
            Some(room) => {
                let seen_ms = room
                    .seen_at
                    .checked_duration_since(t0)
                    .map(|d| d.as_millis() as i64)
                    .unwrap_or(0);
                row_dict(&addr, &room.info, now_ms, seen_ms)
            }
            None => VarDictionary::new(),
        }
    }

    /// 写本机房间信息（原版 `set_room_info` `0x3ddeb4`）。
    ///
    /// `address` 字段**由 Rust 生成**：`"[::1]:<port>"`（原版 `IpAddr::from_str("::1")`，
    /// 模块文档 §3.3）—— 调用方不许自己拼。
    #[func]
    fn set_room_info(
        &mut self,
        room_name: GString,
        game_state: GString,
        current_player_count: i64,
        axis_mode: GString,
        function_mode: GString,
        turn_mode: GString,
        time_mode: GString,
        locked: bool,
        port: i64,
    ) {
        // T66：`Broadcast` = 原版 `struct GameInfo`（5 个真枚举字段），GDScript 传进来的是**线上名字**
        // ⇒ 按变体名解析；**任一名字非法就整条不写**（与 serde「未知变体 = 反序列化失败」同口径，
        // 也正是 `docs/115` §5.3 变体 E 观测到的行为）。
        let (Some(game_state), Some(axis_mode), Some(function_mode), Some(turn_mode), Some(time_mode)) = (
            crate::turnstate::GameState::from_str(&game_state.to_string()),
            crate::graphwar_mode_manager::AxisMode::from_str(&axis_mode.to_string()),
            crate::graphwar_mode_manager::FunctionMode::from_str(&function_mode.to_string()),
            crate::graphwar_turn_manager::TurnMode::from_str(&turn_mode.to_string()),
            crate::graphwar_mode_manager::TimeMode::from_str(&time_mode.to_string()),
        ) else {
            return;
        };
        let info = Broadcast {
            room_name: room_name.to_string(),
            game_state,
            current_player_count: u32::try_from(current_player_count.max(0)).unwrap_or(0),
            // 稍后由 `set_room_info` 覆盖成 `[::1]:port`
            address: String::new(),
            axis_mode,
            function_mode,
            turn_mode,
            time_mode,
            locked,
        };
        let p = u16::try_from(port.max(0)).unwrap_or(0);
        self.inner.set_room_info(info, p);
    }

    /// 到点要发出去的那条 JSON（原版 `GameInfo::serialize` + `send_to`；**没有换行**）。
    ///
    /// 没写过本机房间 ⇒ 空串。
    #[func]
    fn broadcast_payload(&self) -> GString {
        match self.inner.broadcast_payload() {
            Some(s) => GString::from(s.as_str()),
            None => GString::from(""),
        }
    }

    /// `"[::1]:<port>"` —— 广播 `address` 字段的唯一形态（模块文档 §3.3）。
    #[func]
    fn local_address(port: i64) -> GString {
        let p = u16::try_from(port.max(0)).unwrap_or(0);
        GString::from(lan::local_broadcast_address(p).as_str())
    }

    /// Whether this is one of the recovered TimeMode enum names, including TimerInf.
    #[func]
    fn time_mode_known(s: GString) -> bool {
        is_known_time_mode(s.to_string().as_str())
    }

    /// 解析一条广播原文（不动表；给自检/排障用）。不合格 ⇒ `{}`。
    ///
    /// 与 [`GwLanV6::ingest`] **同一套判据**：变体 B/D（事件外壳）⇒ 空（T76 起由
    /// `Broadcast::parse` 的「只认顶层 9 字段」直接拒）；`time_mode` 形状不对（变体 E）⇒ 空。
    /// 这样"能被解析"就等价于"能进房间表"。
    #[func]
    fn parse_broadcast(text: GString) -> VarDictionary {
        let t = text.to_string();
        let t = t.trim();
        // 与 `ingest` 同一套判据（T76 起全部在 `Broadcast::parse` 里）：
        // 变体 B/D 由"只认顶层 9 字段"拒，变体 E 由枚举严格解析拒。
        match Broadcast::parse(t) {
            Some(info) if is_known_time_mode(info.time_mode.as_str()) => {
                let mut d = VarDictionary::new();
                d.set("room_name", &GString::from(info.room_name.as_str()));
                d.set("game_state", &GString::from(info.game_state.as_str()));
                d.set("current_player_count", info.current_player_count);
                d.set("address", &GString::from(info.address.as_str()));
                d.set("axis_mode", &GString::from(info.axis_mode.as_str()));
                d.set("function_mode", &GString::from(info.function_mode.as_str()));
                d.set("turn_mode", &GString::from(info.turn_mode.as_str()));
                d.set("time_mode", &GString::from(info.time_mode.as_str()));
                d.set("locked", info.locked);
                d.set("time_mode_known", true);
                d
            }
            _ => VarDictionary::new(),
        }
    }

    /// 诊断计数：`ingests` / `expired_total`。
    #[func]
    fn counts(&self) -> VarDictionary {
        let mut d = VarDictionary::new();
        d.set("ingests", self.ingests);
        d.set("expired_total", self.expired_total);
        d.set("rooms", self.inner.rooms.len() as i64);
        d
    }

    /// 出处自检：每个值的 Rust 常量/函数 + 指令地址 + 档位。
    #[func]
    fn provenance() -> VarDictionary {
        let mut d = VarDictionary::new();
        d.set("module", &GString::from("graphwar_lan_broadcaster_v6"));
        d.set("entry_ttl_secs", lan::ENTRY_TTL_SECS as i64);
        d.set(
            "entry_ttl_evidence",
            &GString::from(
                "arm64 0x3de6d4 bl Instant::now + 0x3de6e0 bl Sub for Instant + \
                 0x3de6e4 cmp x0,#0xa + 0x3de6e8 b.lo => secs >= 10 删",
            ),
        );
        d.set("broadcast_period_secs", lan::BROADCAST_PERIOD_SECS as i64);
        d.set(
            "broadcast_period_evidence",
            &GString::from(
                "arm64 0x3de7c8 cbz x0 / 0x3de7cc cmp x0,#1 / 0x3de7d0 b.ne / 0x3de7d4 cbz w1 \
                 => elapsed > 1 s",
            ),
        );
        d.set("recv_buf", lan::RECV_BUF as i64);
        d.set(
            "key_is_sender_addr",
            &GString::from("HashMap<SocketAddr,_> @+0x78；insert 0x3de638（不是报文 address 字段）"),
        );
        d.set(
            "group_addr",
            &GString::from(lan::GROUP_ADDR_V6),
        );
        d.set("local_addr", &GString::from(lan::LOCAL_ADDR));
        d.set("evidence_grade", &GString::from("逐位（TTL/周期/组播地址）+ 观测（表键、9 字段形状）"));
        d
    }
}
