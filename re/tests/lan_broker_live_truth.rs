//! Wave 3C 网络前置实跑集成测试（LAN 实时 UDP 广播/监听 + Global Broker 实时 TCP + `GraphwarBackend` + `LanVBoxCore`）。
//!
//! 原版双端查表与点击样本在内存中对拍，网络场景使用本机回环。
//! 1. LAN 发送节拍、发送方地址、广播改写、房间去重和 TTL。
//! 2. Broker 首帧、分块到达、房间增删、关闭与重新进房。GameHeartbeat
//!    仅作宿主对意外事件的容错测试，真实下行样本没有此事件。
//! 3. 后端同时驱动两张表，验证 LanVBoxCore 实际选表、点击与移除。
use std::collections::HashMap;
use std::io::{self, Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream, UdpSocket};
use std::sync::mpsc::{self, Sender};
use std::thread;
use std::time::{Duration, Instant};

use gw2_rebuild::_scaffold::broker::{game_info_event, game_removed_event};
use gw2_rebuild::_scaffold::protocol::Broadcast;
use gw2_rebuild::graphwar_backend::{
    GraphwarBackend,
    FALLBACK_SOCKET_ADDR, GLOBAL_SERVER_URL,
};
use gw2_rebuild::graphwar_lan_broadcaster_v6::{
    GraphwarLanBroadcasterV6, BIND_ADDR, BROADCAST_PERIOD_SECS, DEFAULT_BROADCAST_PORT,
    ENTRY_TTL_SECS, GROUP_ADDR_V6, LOCAL_ADDR,
};
use gw2_rebuild::graphwar_lan_vbox::{LanVBoxCore, LanVBoxHost, RoomRowView, RoomSnapshot, RowId};
use gw2_rebuild::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use gw2_rebuild::graphwar_server_broker_handler::{
    GraphwarServerBrokerHandler, BROKER_CONNECT_TIMEOUT_SECS, DEFAULT_BROKER_PORT,
    DEFAULT_BROKER_URL, FALLBACK_BROKER_ADDR,
};
use gw2_rebuild::graphwar_stream_buffer::{decode_len, LEN_PREFIX_LEN};
use gw2_rebuild::graphwar_turn_manager::TurnMode;
use gw2_rebuild::server_broker_request_connection::VERSION;
use gw2_rebuild::turnstate::GameState;


/// 还原原版 32 字节 SocketAddr 的值，忽略不参与哈希和相等比较的填充。
fn fixture_addr(value: &serde_json::Value) -> SocketAddr {
    use std::net::{Ipv4Addr, Ipv6Addr, SocketAddrV6};
    let hex = value.as_str().unwrap();
    let raw: [u8; 32] = std::array::from_fn(|i| {
        u8::from_str_radix(&hex[i * 2..i * 2 + 2], 16).unwrap()
    });
    let u16_at = |n| u16::from_le_bytes(raw[n..n+2].try_into().unwrap());
    let u32_at = |n| u32::from_le_bytes(raw[n..n+4].try_into().unwrap());
    match u16_at(0) {
        0 => SocketAddr::new(Ipv4Addr::new(raw[2], raw[3], raw[4], raw[5]).into(), u16_at(6)),
        1 => {
            let ip: [u8; 16] = raw[4..20].try_into().unwrap();
            SocketAddrV6::new(Ipv6Addr::from(ip), u16_at(28), u32_at(20), u32_at(24)).into()
        }
        tag => panic!("unexpected address tag {tag}"),
    }
}

#[test]
fn join_rechecks_lan_then_global_as_on_both_platforms() {
    use gw2_rebuild::graphwar_lan_broadcaster_v6::LanGameInfoInt;
    #[cfg(target_pointer_width = "64")]
    assert_eq!(std::mem::size_of::<(SocketAddr, LanGameInfoInt)>(), 120);
    for line in include_str!("../fixtures/room_lookup_truth.jsonl").lines() {
        let r: serde_json::Value = serde_json::from_str(line).unwrap();
        let case = r["case"].as_str().unwrap();
        let key = fixture_addr(&r["key"]);
        let query = fixture_addr(&r["query"]);
        let mut lan = GraphwarLanBroadcasterV6::new(0);
        let mut broker = GraphwarServerBrokerHandler::new();
        if r["lan"] == true {
            lan.rooms.insert(key, LanGameInfoInt {
                info: sample_broadcast("LAN", GameState::Setup, 1, "198.51.100.1:36120", false),
                seen_at: Instant::now(),
            });
        }
        if r["broker"] == true {
            broker.rooms.insert(key, sample_broadcast("Global", GameState::Setup, 1, "[2001:db8::1]:36121", false));
        }
        let mut hits = Vec::new();
        if lan.get_game_info(&query).is_some() {
            hits.push("lan");
        }
        if broker.get_game_info(&query).is_some() {
            hits.push("global");
        }
        assert_eq!(r["hits"], serde_json::json!(hits), "{case}");
        let mut host = TestLanVBoxHost::from_broker(&broker);
        host.lan = r["lan"].as_bool().map(|_| &lan);
        host.broker = r["broker"].as_bool().map(|_| &broker);
        host.lan_without_target = r["no_target"].as_bool().unwrap();
        let (tx, rx) = mpsc::channel();
        let result = LanVBoxCore::<RowId>::handle_join_button_click(query, &tx, &host);
        let sent: Vec<_> = r["sent"].as_array().unwrap().iter().map(fixture_addr).collect();
        assert_eq!(r["lookups"], serde_json::json!(*host.lookups.borrow()), "{case}");
        assert_eq!(sent.first().copied(), result, "{case}");
        assert_eq!(rx.try_iter().collect::<Vec<_>>(), sent, "{case}");
    }
}


fn sample_broadcast(
    name: &str,
    state: GameState,
    players: u32,
    address: &str,
    locked: bool,
) -> Broadcast {
    Broadcast {
        room_name: name.to_string(),
        game_state: state,
        current_player_count: players,
        address: address.parse().unwrap(),
        axis_mode: AxisMode::EveryUnit,
        function_mode: FunctionMode::NormalFunction,
        turn_mode: TurnMode::SequentialTurns,
        time_mode: TimeMode::Timer1m,
        locked,
    }
}

fn read_framed_json(stream: &mut TcpStream) -> io::Result<String> {
    let mut hdr = [0u8; LEN_PREFIX_LEN];
    stream.read_exact(&mut hdr)?;
    let len = usize::from(decode_len(hdr));
    let mut body = vec![0u8; len];
    stream.read_exact(&mut body)?;
    String::from_utf8(body).map_err(|e| io::Error::new(io::ErrorKind::InvalidData, e))
}

fn expected_version() -> String {
    format!(
        r#"{{"VersionInfo":{{"version":"{VERSION}","system":"{}"}}}}"#,
        std::env::consts::OS
    )
}

fn encode_frame(json: &str) -> Vec<u8> {
    let mut out = u16::try_from(json.len()).unwrap().to_be_bytes().to_vec();
    out.extend_from_slice(json.as_bytes());
    out
}

fn poll_until(timeout: Duration, mut cond: impl FnMut() -> bool) -> bool {
    let deadline = Instant::now() + timeout;
    while Instant::now() < deadline {
        if cond() {
            return true;
        }
        thread::sleep(Duration::from_millis(5));
    }
    cond()
}

/// 内存测试宿主：把 `GraphwarLanBroadcasterV6` / `GraphwarServerBrokerHandler`（或直接 `GraphwarBackend`）
/// 的实时房间表接到真实 `LanVBoxCore`。
struct TestLanVBoxHost<'a> {
    visible: bool,
    lan: Option<&'a GraphwarLanBroadcasterV6>,
    lan_without_target: bool,
    lookups: std::cell::RefCell<Vec<&'static str>>,
    broker: Option<&'a GraphwarServerBrokerHandler>,
    backend: Option<&'a GraphwarBackend>,
    next_id: RowId,
    rows: HashMap<RowId, (SocketAddr, Sender<SocketAddr>, Option<RoomRowView>)>,
    freed: Vec<RowId>,
    started_remote: Vec<SocketAddr>,
}

impl<'a> TestLanVBoxHost<'a> {
    fn from_broker(broker: &'a GraphwarServerBrokerHandler) -> Self {
        Self {
            visible: true,
            lan: None,
            lan_without_target: false,
            lookups: Default::default(),
            broker: Some(broker),
            backend: None,
            next_id: 1,
            rows: HashMap::new(),
            freed: Vec::new(),
            started_remote: Vec::new(),
        }
    }

    fn from_backend(backend: &'a GraphwarBackend) -> Self {
        Self {
            visible: true,
            lan: None,
            lan_without_target: false,
            lookups: Default::default(),
            broker: None,
            backend: Some(backend),
            next_id: 1,
            rows: HashMap::new(),
            freed: Vec::new(),
            started_remote: Vec::new(),
        }
    }

    fn row_view(&self, id: RowId) -> Option<&RoomRowView> {
        self.rows.get(&id).and_then(|(_, _, v)| v.as_ref())
    }

    fn click_join(&self, id: RowId) -> Option<SocketAddr> {
        let (addr, tx, _) = self.rows.get(&id)?;
        LanVBoxCore::<RowId>::handle_join_button_click(*addr, tx, self)
    }
}

impl<'a> LanVBoxHost for TestLanVBoxHost<'a> {
    type RowHandle = RowId;

    fn is_visible_in_tree(&self) -> bool {
        self.visible
    }

    fn start_client_to_remote_server(&mut self, addr: SocketAddr) {
        self.started_remote.push(addr);
    }

    fn lan_rooms(&self) -> Option<Vec<(SocketAddr, RoomSnapshot)>> {
        if let Some(b) = self.backend {
            return b.lan_rooms();
        }
        self.lan.map(|l| l.get_games())
    }

    fn broker_rooms(&self) -> Option<Vec<(SocketAddr, RoomSnapshot)>> {
        if let Some(b) = self.backend {
            return b.broker_rooms();
        }
        self.broker.map(|h| h.get_games())
    }

    fn get_lan_game_info(&self, addr: &SocketAddr) -> Option<RoomSnapshot> {
        if let Some(b) = self.backend {
            return b.get_lan_game_info(addr);
        }
        let lan = self.lan?;
        self.lookups.borrow_mut().push("lan");
        let mut room = lan.get_room_snapshot(addr)?;
        if self.lan_without_target {
            room.address = None;
        }
        Some(room)
    }

    fn get_broker_game_info(&self, addr: &SocketAddr) -> Option<RoomSnapshot> {
        if let Some(b) = self.backend {
            return b.get_broker_game_info(addr);
        }
        let broker = self.broker?;
        self.lookups.borrow_mut().push("global");
        broker.get_room_snapshot(addr)
    }

    fn instantiate_room_row(&mut self, addr: SocketAddr, join_tx: Sender<SocketAddr>) -> RowId {
        let id = self.next_id;
        self.next_id += 1;
        self.rows.insert(id, (addr, join_tx, None));
        id
    }

    fn update_room_row(&mut self, row: &mut RowId, view: &RoomRowView) {
        if let Some((_, _, slot)) = self.rows.get_mut(row) {
            *slot = Some(view.clone());
        }
    }

    fn queue_free_row(&mut self, row: RowId) {
        self.rows.remove(&row);
        self.freed.push(row);
    }
}

#[test]
fn game_info_address_is_required_on_the_wire() {
    use gw2_rebuild::graphwar_event::GraphwarEvent;
    let mut total = 0;
    for line in include_str!("../fixtures/room_entries.jsonl").lines() {
        let r: serde_json::Value = serde_json::from_str(line).unwrap();
        let Some(wire) = r["wire"].as_str() else {
            continue;
        };
        total += 1;
        let decoded = GraphwarEvent::deserialize(wire.as_bytes());
        assert_eq!(decoded.is_some(), r["accepted"], "{wire}");
        if let Some(event) = decoded {
            assert_eq!(event.serialize().unwrap(), wire.as_bytes());
            let GraphwarEvent::GameInfo(e) = event else {
                panic!("{wire}")
            };
            assert_eq!(r["tag"], u8::from(e.game_info.address.is_ipv6()));
        }
    }
    assert_eq!(total, 5);
}

/// Replay the captured Linux list on the engine-free host. IDs are names for
/// created nodes. Subsequent clicks and retention must reuse those same nodes.
#[test]
fn list_frames_keep_rows_and_recheck_current_addresses_before_connecting() {
    use gw2_rebuild::graphwar_lan_broadcaster_v6::LanGameInfoInt;
    use serde_json::{json, Value};
    fn source(v: &Value) -> Option<(SocketAddr, Broadcast)> {
        let key = v["key"].as_str()?.parse().unwrap();
        let mut info = sample_broadcast(
            v["title"].as_str().unwrap(),
            GameState::Setup,
            v["count"].as_u64().unwrap().try_into().unwrap(),
            v["address"].as_str().unwrap(),
            v["locked"].as_bool().unwrap(),
        );
        let [axis, function, turn, time]: [usize; 4] =
            serde_json::from_value(v["modes"].clone()).unwrap();
        info.axis_mode = AxisMode::ALL[axis];
        info.function_mode = FunctionMode::ALL[function];
        info.turn_mode = TurnMode::ALL[turn];
        info.time_mode = TimeMode::ALL[time];
        Some((key, info))
    }

    let frames: Vec<_> = include_str!("../fixtures/room_list_truth.jsonl")
        .lines()
        .map(|s| {
            let r: Value = serde_json::from_str(s).unwrap();
            let mut lan = GraphwarLanBroadcasterV6::new(0);
            let mut broker = GraphwarServerBrokerHandler::new();
            if let Some((key, info)) = source(&r["lan"]) {
                lan.rooms.insert(
                    key,
                    LanGameInfoInt {
                        info,
                        seen_at: Instant::now(),
                    },
                );
            }
            broker.rooms.extend(source(&r["broker"]));
            (r, lan, broker)
        })
        .collect();
    assert_eq!(frames.len(), 17);
    let mut host = TestLanVBoxHost::from_broker(&frames[0].2);
    let mut list = LanVBoxCore::new();
    for (r, lan, broker) in &frames {
        let case = r["case"].as_str().unwrap();
        let steps = r["steps"].as_array().unwrap();
        let args = |action: &str| {
            steps
                .iter()
                .filter(|s| s[0] == action)
                .map(|s| s[1].clone())
                .collect::<Vec<_>>()
        };
        host.visible = r["visible"].as_bool().unwrap();
        host.lan = (!r["lan"].is_null()).then_some(lan);
        host.broker = (!r["broker"].is_null()).then_some(broker);
        host.freed.clear();
        host.started_remote.clear();
        list.set_room_source(r["show_global"].as_bool().unwrap(), &mut host);
        for id in r["clicks"].as_array().unwrap() {
            let id = id.as_u64().unwrap();
            assert!(host.rows.contains_key(&id), "{case}");
            host.click_join(id);
        }
        assert_eq!(json!(host.lookups.take()), r["clicked"], "{case}");
        let created = args("instantiate");
        if let Some(id) = created.first() {
            host.next_id = id.as_u64().unwrap();
        }
        let changes = list.process(&mut host);
        assert_eq!(json!(host.started_remote), Value::Array(args("connect")), "{case}");
        assert_eq!(json!(host.lookups.take()), r["retain"], "{case}");
        assert_eq!(changes.created.len(), created.len(), "{case}");
        assert_eq!(json!(host.freed), Value::Array(args("free")), "{case}");
        let rows = r["rows"].as_object().unwrap();
        assert_eq!(host.rows.len(), rows.len(), "{case}");
        assert_eq!(
            changes.created.len() + changes.refreshed.len(),
            args("disabled").len(),
            "{case}"
        );
        for (key, row) in rows {
            let id = row[0].as_u64().unwrap();
            assert_eq!(list.row(&key.parse().unwrap()), Some(&id), "{case}");
            if changes.source_present {
                let view = host.row_view(id).unwrap();
                assert_eq!(
                    args("disabled"),
                    [json!(u8::from(view.join_disabled))],
                    "{case}"
                );
                assert_eq!(
                    args("text"),
                    [json!(view.room_name), json!(view.player_count_text)],
                    "{case}"
                );
                // Each controlled texture table maps mode n to base ID + n.
                assert_eq!(
                    args("icon"),
                    [
                        json!(10 + view.axis_mode as u8),
                        json!(20 + view.function_mode as u8),
                        json!(30 + view.turn_mode as u8),
                        json!(40 + view.time_mode as u8),
                    ],
                    "{case}"
                );
            }
        }
    }
}

// ===========================================================================
// 1. Live UDP LAN broadcast + discovery + address rewrite + 10s TTL + teardown
// ===========================================================================

#[test]
fn lan_live_udp_broadcast_discovery_address_rewrite_and_ttl_expiry() {
    assert_eq!(DEFAULT_BROADCAST_PORT, 42968);
    assert_eq!(BROADCAST_PERIOD_SECS, 1);
    assert_eq!(ENTRY_TTL_SECS, 10);
    assert_eq!(GROUP_ADDR_V6, "ff02::1");
    assert_eq!(BIND_ADDR, "::");
    assert_eq!(LOCAL_ADDR, "::1");

    let loop_any: SocketAddr = "127.0.0.1:0".parse().unwrap();
    let mut listener = GraphwarLanBroadcasterV6::new(0);
    let listener_addr = listener.start_on(loop_any, loop_any).expect("listener bind loopback");
    assert!(listener.is_live());
    assert_eq!(listener.local_addr(), Some(listener_addr));

    let mut host = GraphwarLanBroadcasterV6::new(0);
    let host_addr = host.start_on(loop_any, listener_addr).expect("host bind loopback");
    assert!(host.is_live());
    assert_eq!(host.local_addr(), Some(host_addr));

    // 配置本机房间：线上 address 字段固定为 [::1]:35245
    host.publish(
        sample_broadcast("Alpha LAN", GameState::Setup, 3, "192.0.2.3:4567", false),
        35245,
    );
    let payload = host.broadcast_payload().unwrap();
    assert!(payload.contains("\"address\":\"[::1]:35245\""));
    assert!(!payload.contains('\n'));

    // 精确检验 1 秒严格大于（> 1s）的节拍闸
    let t0 = host.last_broadcast;
    let at_exact_1s = host.process_at(t0 + Duration::from_secs(1));
    assert!(!at_exact_1s.broadcast_sent, "整 1.000s 不应发广播");
    assert_eq!(host.last_broadcast, t0);

    let after_1s = host.process_at(t0 + Duration::from_millis(1001));
    assert!(after_1s.broadcast_sent, "超过 1s 必须发出真实 UDP 广播");
    assert_eq!(host.last_broadcast, t0 + Duration::from_millis(1001));

    // 接收端通过真实内核 UDP 套接字收到该报文
    let t_recv = t0 + Duration::from_millis(1050);
    let got_host = poll_until(Duration::from_secs(1), || {
        let tick = listener.process_at(t_recv);
        tick.received > 0 || listener.get_game_info(&host_addr).is_some()
    });
    assert!(got_host, "listener 应在环回 UDP 上收到广播");

    // 三平台逐位语义：键为 UDP 发送方地址，值内 address 主机部被覆写为发送方 IP + 游戏 TCP 端口
    let discovered = listener
        .get_game_info(&host_addr)
        .expect("host room must be keyed by UDP sender addr");
    assert_eq!(discovered.room_name, "Alpha LAN");
    assert_eq!(discovered.current_player_count, 3);
    assert_eq!(
        discovered.address.to_string(), "127.0.0.1:35245",
        "收包必须把 [::1]:35245 覆写为发送方 IP + 游戏 TCP 端口"
    );

    let snap = listener
        .get_room_snapshot(&host_addr)
        .expect("snapshot lookup");
    assert_eq!(snap.room_name, "Alpha LAN");
    assert_eq!(snap.current_player_count, 3);
    assert_eq!(snap.address, Some("127.0.0.1:35245".parse().unwrap()));
    assert_eq!(listener.get_games().len(), 1);

    // 同时验证收侧兼容带尾随 '\n' 的 9 字段 JSON 报文（独立发送方产生独立条目）
    let raw_sender = UdpSocket::bind("127.0.0.1:0").unwrap();
    let raw_sender_addr = raw_sender.local_addr().unwrap();
    let newline_json = format!(
        "{}\n",
        sample_broadcast("Newline LAN", GameState::Setup, 1, "[::1]:35246", true).to_json()
    );
    raw_sender
        .send_to(newline_json.as_bytes(), listener_addr)
        .unwrap();
    let got_newline = poll_until(Duration::from_secs(1), || {
        listener.process_at(t_recv);
        listener.get_game_info(&raw_sender_addr).is_some()
    });
    assert!(got_newline, "收侧必须兼容尾随换行的 9 字段 JSON");
    assert_eq!(listener.get_games().len(), 2);
    assert_eq!(
        listener
            .get_room_snapshot(&raw_sender_addr)
            .unwrap()
            .address,
        Some("127.0.0.1:35246".parse().unwrap())
    );
    assert!(listener.get_room_snapshot(&raw_sender_addr).unwrap().locked);

    // 精确检验 10 秒 TTL 过期（9.999s 保留，10.000s 全部清除）
    let tick_before_ttl = listener.process_at(t_recv + Duration::from_millis(9999));
    assert_eq!(tick_before_ttl.expired, 0);
    assert_eq!(listener.get_games().len(), 2);

    let tick_at_ttl = listener.process_at(t_recv + Duration::from_secs(10));
    assert_eq!(tick_at_ttl.expired, 2);
    assert!(listener.get_games().is_empty());

    // 停机释放套接字：端口必须立刻可重新绑定（零句柄泄漏）
    drop(listener);
    drop(host);

    let rebind_listener = UdpSocket::bind(listener_addr);
    let rebind_host = UdpSocket::bind(host_addr);
    assert!(
        rebind_listener.is_ok(),
        "listener stop() 后端口必须立刻可重绑: {:?}",
        rebind_listener.err()
    );
    assert!(
        rebind_host.is_ok(),
        "host stop() 后端口必须立刻可重绑: {:?}",
        rebind_host.err()
    );
}

#[test]
fn lan_live_bind_error_handled_gracefully_without_panic() {
    let blocker = UdpSocket::bind("127.0.0.1:0").expect("bind blocker socket");
    let occupied = blocker.local_addr().unwrap();

    let mut lan = GraphwarLanBroadcasterV6::new(occupied.port());
    let err = lan
        .start_on(occupied, occupied)
        .expect_err("occupied port must return io::Error");
    assert_eq!(err.kind(), io::ErrorKind::AddrInUse);
    assert!(!lan.is_live());
    assert_eq!(lan.local_addr(), None);

    // GraphwarBackend 侧同样不得留下半开槽位
    let mut backend = GraphwarBackend::default();
    let backend_err = backend
        .start_lan_broadcaster_live_with_addrs(occupied, occupied)
        .expect_err("backend live LAN start must propagate bind error");
    assert_eq!(backend_err.kind(), io::ErrorKind::AddrInUse);
    assert_eq!(backend.lan_broadcaster.as_ref().unwrap().port, occupied.port());
    assert_eq!(backend.lan_rooms(), Some(vec![]));
    assert!(!backend.is_live_lan_running());
    backend.stop_lan_broadcaster();
    assert!(backend.lan_rooms().is_none());
}

// ===========================================================================
// 2. Live TCP Mock Broker: VersionInfo -> GameInfo -> GameHeartbeat -> GameRemoved -> LanVBoxCore
// ===========================================================================

#[test]
fn broker_live_tcp_mock_gameinfo_heartbeat_removed_and_lan_vbox_integration() {
    assert_eq!(DEFAULT_BROKER_URL, GLOBAL_SERVER_URL);
    assert_eq!(DEFAULT_BROKER_URL, "https://graphwar.com/graphwar_II_ip.txt");
    assert_eq!(DEFAULT_BROKER_PORT, 42970);
    assert_eq!(FALLBACK_BROKER_ADDR, FALLBACK_SOCKET_ADDR);
    assert_eq!(BROKER_CONNECT_TIMEOUT_SECS, 60);

    let listener = TcpListener::bind("127.0.0.1:0").expect("bind mock broker");
    let broker_addr = listener.local_addr().unwrap();
    let (cmd_tx, cmd_rx) = mpsc::channel::<Vec<u8>>();
    let (ver_tx, ver_rx) = mpsc::channel::<String>();

    let server_thread = thread::spawn(move || {
        let (mut stream, _) = listener.accept().expect("mock broker accept");
        stream
            .set_read_timeout(Some(Duration::from_secs(3)))
            .unwrap();
        let first_frame = read_framed_json(&mut stream).expect("read VersionInfo");
        ver_tx.send(first_frame).unwrap();

        while let Ok(bytes) = cmd_rx.recv() {
            if bytes.is_empty() {
                break;
            }
            if stream.write_all(&bytes).is_err() {
                break;
            }
            let _ = stream.flush();
        }
    });

    let mut backend = GraphwarBackend::default();
    assert!(backend.start_server_broker_handler_live(Some(broker_addr)));
    assert!(!backend.start_server_broker_handler_live(Some(broker_addr)), "幂等守卫：不可重复启动");

    // 1. 验证首帧 VersionInfo 逐字节一致
    let first = ver_rx
        .recv_timeout(Duration::from_secs(2))
        .expect("VersionInfo handshake");
    assert_eq!(first, expected_version());
    assert!(poll_until(Duration::from_secs(1), || backend.is_live_broker_connected()));

    // 2. 发送完整 GameInfo + 拆分（半帧）GameInfo + GameHeartbeat + 更新的 GameInfo
    let room1_addr: SocketAddr = "127.0.0.1:36101".parse().unwrap();
    let room2_addr: SocketAddr = "127.0.0.1:36102".parse().unwrap();

    let ev1 = game_info_event(&sample_broadcast(
        "Global Alpha",
        GameState::Setup,
        2,
        "127.0.0.1:36101",
        false,
    ));
    let ev2 = game_info_event(&sample_broadcast(
        "Global Locked",
        GameState::Setup,
        4,
        "127.0.0.1:36102",
        true,
    ));
    let frame2 = encode_frame(&ev2);
    let split = frame2.len() / 2;

    cmd_tx.send(encode_frame(&ev1)).unwrap();
    // 先发第二帧的前半段，验证非阻塞半帧不会断开连接也不会读出脏数据
    cmd_tx.send(frame2[..split].to_vec()).unwrap();

    assert!(poll_until(Duration::from_secs(1), || {
        let _ = backend.process_live_network().broker.unwrap();
        backend.broker.as_ref().unwrap().len() == 1
    }));
    assert!(backend.is_live_broker_connected(), "半帧期间连接必须保持健康");
    assert_eq!(backend.get_broker_game_info(&room1_addr).unwrap().room_name, "Global Alpha");

    // 补发第二帧后半段 + GameHeartbeat + room1 玩家数更新为 3
    cmd_tx.send(frame2[split..].to_vec()).unwrap();
    cmd_tx
        .send(encode_frame(r#"{"GameHeartbeat":{}}"#))
        .unwrap();
    let ev1_updated = game_info_event(&sample_broadcast(
        "Global Alpha",
        GameState::Setup,
        3,
        "127.0.0.1:36101",
        false,
    ));
    cmd_tx.send(encode_frame(&ev1_updated)).unwrap();

    assert!(poll_until(Duration::from_secs(1), || {
        let _ = backend.process_live_network().broker.unwrap();
        backend.broker.as_ref().unwrap().len() == 2
            && backend.live_broker_unexpected() == 1
            && backend
                .get_broker_game_info(&room1_addr)
                .is_some_and(|r| r.current_player_count == 3)
    }));

    // 3. 把实时 Broker 房间表直接接入 LanVBoxCore（Global 页）
    let mut vbox: LanVBoxCore<RowId> = LanVBoxCore::new();
    {
        let mut host = TestLanVBoxHost::from_backend(&backend);
        assert!(vbox.set_room_source(true, &mut host));
        let frame = vbox.process(&mut host);
        assert!(frame.visible);
        assert!(frame.source_present);
        assert_eq!(frame.created.len(), 2);
        assert!(frame.removed.is_empty());
        assert_eq!(vbox.row_count(), 2);

        let r1 = *vbox.row(&room1_addr).unwrap();
        let r2 = *vbox.row(&room2_addr).unwrap();
        let v1 = host.row_view(r1).unwrap();
        let v2 = host.row_view(r2).unwrap();
        assert_eq!(v1.room_name, "Global Alpha");
        assert_eq!(v1.player_count_text, "  3  ");
        assert!(!v1.join_disabled);
        assert_eq!(v2.room_name, "Global Locked");
        assert_eq!(v2.player_count_text, "  4  ");
        assert!(v2.join_disabled);

        // 点击 Join 投递到通道，下一帧才派发 start_client_to_remote_server
        assert_eq!(host.click_join(r1), Some(room1_addr));
        assert!(host.started_remote.is_empty());

        let frame2 = vbox.process(&mut host);
        assert_eq!(frame2.drained_joins, vec![room1_addr]);
        assert_eq!(host.started_remote, vec![room1_addr]);
        assert!(frame2.created.is_empty(), "已有行必须复用而非重建");
        assert_eq!(frame2.refreshed.len(), 2);
    }

    // 4. 非 Setup 状态的 GameInfo（自动移除）+ GameRemoved
    let ev1_started = game_info_event(&sample_broadcast(
        "Global Alpha",
        GameState::WaitingForFunctions,
        3,
        "127.0.0.1:36101",
        false,
    ));
    cmd_tx.send(encode_frame(&ev1_started)).unwrap();
    assert!(poll_until(Duration::from_secs(1), || {
        let _ = backend.process_live_network().broker.unwrap();
        backend.get_broker_game_info(&room1_addr).is_none()
    }));
    assert_eq!(backend.broker.as_ref().unwrap().len(), 1);

    cmd_tx
        .send(encode_frame(&game_removed_event("127.0.0.1:36102")))
        .unwrap();
    assert!(poll_until(Duration::from_secs(1), || {
        let _ = backend.process_live_network().broker.unwrap();
        backend.broker.as_ref().unwrap().is_empty()
    }));

    // 下一帧 LanVBoxCore 必须对两间已移除房间执行 queue_free
    {
        let mut host = TestLanVBoxHost::from_backend(&backend);
        let frame = vbox.process(&mut host);
        assert_eq!(frame.removed.len(), 2);
        assert_eq!(vbox.row_count(), 0);
        assert_eq!(host.freed.len(), 2);
    }

    // 5. 干净停机与线程退出
    assert!(backend.stop_server_broker_handler());
    assert!(!backend.is_live_broker_connected());
    let _ = cmd_tx.send(Vec::new());
    server_thread.join().expect("mock broker thread clean exit");
}

#[test]
fn broker_live_disconnect_clears_rooms_and_reconnects() {
    let listener = TcpListener::bind("127.0.0.1:0").expect("bind mock broker");
    let broker_addr = listener.local_addr().unwrap();

    let server_thread = thread::spawn(move || {
        // 第 1 次连接：推 1 条房间信息后主动关闭 TCP，触发 EOF
        let (mut s1, _) = listener.accept().expect("accept #1");
        let _ = read_framed_json(&mut s1).expect("ver #1");
        let ev1 = game_info_event(&sample_broadcast(
            "Before Drop",
            GameState::Setup,
            2,
            "127.0.0.1:36201",
            false,
        ));
        s1.write_all(&encode_frame(&ev1)).unwrap();
        s1.flush().unwrap();
        // 给对端读取的时间再优雅关闭
        thread::sleep(Duration::from_millis(40));
        drop(s1);

        // 第 2 次连接（重连）：推一条新房间信息并保持直到客户端关闭
        let (mut s2, _) = listener.accept().expect("accept #2");
        let _ = read_framed_json(&mut s2).expect("ver #2");
        let ev2 = game_info_event(&sample_broadcast(
            "After Reconnect",
            GameState::Setup,
            1,
            "127.0.0.1:36202",
            false,
        ));
        s2.write_all(&encode_frame(&ev2)).unwrap();
        s2.flush().unwrap();
        let mut drain = [0u8; 64];
        let _ = s2.read(&mut drain);
    });

    let mut backend = GraphwarBackend::default();
    assert!(backend.start_server_broker_handler_live(Some(broker_addr)));

    // 收到第 1 条房间信息
    let room1: SocketAddr = "127.0.0.1:36201".parse().unwrap();
    assert!(poll_until(Duration::from_secs(2), || {
        let _ = backend.process_live_network().broker.unwrap();
        backend.get_broker_game_info(&room1).is_some()
    }));

    // 服务端关闭后，原版处理器在读到 EOF 时清空房间表
    let mut saw_disconnect = false;
    assert!(poll_until(Duration::from_secs(2), || {
        let tick = backend.process_live_network().broker.unwrap();
        if tick.disconnected {
            saw_disconnect = true;
        }
        saw_disconnect
    }));
    assert!(
        backend.broker.as_ref().unwrap().is_empty(),
        "broker 断线后原版必须清空 rooms 避免大厅显示僵尸房间"
    );
    assert!(!backend.is_live_broker_connected());
    assert_eq!(backend.live_broker_disconnects(), 1);

    // 重连并收到新房间
    assert!(backend.stop_server_broker_handler());
    assert!(backend.start_server_broker_handler_live(Some(broker_addr)));
    let room2: SocketAddr = "127.0.0.1:36202".parse().unwrap();
    assert!(poll_until(Duration::from_secs(2), || {
        let _ = backend.process_live_network().broker.unwrap();
        backend.get_broker_game_info(&room2).is_some()
    }));
    assert_eq!(
        backend.get_broker_game_info(&room2).unwrap().room_name,
        "After Reconnect"
    );

    backend.stop_server_broker_handler();
    server_thread.join().expect("server thread exit");
}

#[test]
fn broker_live_offline_default_without_addr_is_safe_and_nonblocking() {
    let mut backend = GraphwarBackend::default();
    assert!(!backend.start_server_broker_handler_live(None));
    assert!(!backend.is_live_broker_connected());
    assert!(!backend.live_broker_running());
    assert!(backend.broker_rooms().is_none());
}

#[test]
fn backend_process_live_lan_and_broker_lifecycle_feeding_lan_vbox() {
    // 1. 起一个环回 mock broker，连接后推送 1 间 Global 房间
    let broker_listener = TcpListener::bind("127.0.0.1:0").expect("bind mock broker");
    let broker_addr = broker_listener.local_addr().unwrap();
    let global_room_addr: SocketAddr = "127.0.0.1:36301".parse().unwrap();
    let broker_thread = thread::spawn(move || {
        let (mut stream, _) = broker_listener.accept().expect("accept client backend");
        let ver = read_framed_json(&mut stream).expect("read VersionInfo");
        assert_eq!(ver, expected_version());

        let ev = game_info_event(&sample_broadcast(
            "Backend Global Room",
            GameState::Setup,
            4,
            "127.0.0.1:36301",
            false,
        ));
        stream.write_all(&encode_frame(&ev)).unwrap();
        stream.write_all(&encode_frame(r#"{"GameHeartbeat":{}}"#)).unwrap();
        stream.flush().unwrap();

        // 等待 client_backend.stop_server_broker_handler() 关闭连接
        let mut buf = [0u8; 32];
        let _ = stream.read(&mut buf);
    });

    // 2. 客户端 GraphwarBackend：同时启动活体 LAN 监听 + 活体 Global Broker
    let loop_any: SocketAddr = "127.0.0.1:0".parse().unwrap();
    let mut client_backend = GraphwarBackend::default();
    assert!(client_backend.lan_rooms().is_none());
    assert!(client_backend.broker_rooms().is_none());

    let client_lan_addr = client_backend
        .start_lan_broadcaster_live_with_addrs(loop_any, loop_any)
        .expect("start client live LAN");
    assert!(client_backend.is_live_lan_running());
    assert_eq!(client_backend.live_lan_local_addr(), Some(client_lan_addr));
    assert!(client_backend.start_server_broker_handler_live(Some(broker_addr)));
    assert!(
        !client_backend.start_server_broker_handler_live(Some(broker_addr)),
        "非空槽不得重复安装 broker"
    );

    // 3. 房主 GraphwarBackend：走 GraphwarBackend::process_at 刷新 LanRoomInfo 并广播到 client_lan_addr
    let mut host_backend = GraphwarBackend::default();
    let mut server = gw2_rebuild::graphwar_game_server::GraphwarGameServer::new(None, false);
    server.cached_port = Some(35245);
    host_backend.server = Some(server);
    host_backend.connect_local_server();
    let host_lan_addr = host_backend
        .start_lan_broadcaster_live_with_addrs(loop_any, client_lan_addr)
        .expect("start host live LAN");

    {
        use gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager;
        use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
        let modules = host_backend.client.as_ref().unwrap().modules.borrow();
        let state = modules.get_module::<GraphwarGameStateManager>().unwrap();
        state.borrow_mut().game_name = "Backend LAN Room".into();
        state.borrow_mut().state = GameState::Setup;
        let players = modules.get_module::<GraphwarPlayerManager>().unwrap();
        for id in [101, 102] {
            players.borrow_mut().add_player(id, 1);
        }
    }
    host_backend.lan_broadcaster.as_mut().unwrap().last_broadcast =
        Instant::now() - Duration::from_secs(2);
    host_backend.process(|_, _| unreachable!(), |_, replay| assert!(!replay));
    assert!(host_backend.live_lan_has_room_info());
    assert_eq!(host_backend.live_lan_broadcasts_sent(), 1);

    // 4. 驱动 client_backend.process() 直到同时收到实时 LAN 房间和实时 Broker 房间
    let ready = poll_until(Duration::from_secs(2), || {
        client_backend.process(|_, _| unreachable!(), |_, _| unreachable!());
        client_backend.get_lan_game_info(&host_lan_addr).is_some()
            && client_backend.get_broker_game_info(&global_room_addr).is_some()
            && client_backend.live_broker_unexpected() >= 1
    });
    assert!(ready, "client_backend.process() 必须同时拉起活体 LAN 与 Broker 房间表");
    assert!(client_backend.is_live_broker_connected());

    // 5. 直接把 client_backend 接到 LanVBoxCore，验证 Local -> Global 切换与 Join 派发
    let mut vbox: LanVBoxCore<RowId> = LanVBoxCore::new();
    {
        let mut vbox_host = TestLanVBoxHost::from_backend(&client_backend);
        // 默认 Local（show_global = false）
        let f_local = vbox.process(&mut vbox_host);
        assert!(f_local.source_present);
        assert_eq!(f_local.created, vec![host_lan_addr]);
        let lan_row = *vbox.row(&host_lan_addr).unwrap();
        let lan_view = vbox_host.row_view(lan_row).unwrap();
        assert_eq!(lan_view.room_name, "Backend LAN Room");
        assert_eq!(lan_view.player_count_text, "  2  ");
        assert_eq!(
            vbox_host.click_join(lan_row),
            Some("127.0.0.1:35245".parse().unwrap())
        );

        // 切到 Global（show_global = true）：释放 LAN 行，投影 Broker 行
        assert!(vbox.set_room_source(true, &mut vbox_host));
        assert_eq!(vbox_host.freed, vec![lan_row]);
        let f_global = vbox.process(&mut vbox_host);
        assert_eq!(
            f_global.drained_joins,
            vec!["127.0.0.1:35245".parse().unwrap()]
        );
        assert_eq!(f_global.created, vec![global_room_addr]);
        let global_row = *vbox.row(&global_room_addr).unwrap();
        let global_view = vbox_host.row_view(global_row).unwrap();
        assert_eq!(global_view.room_name, "Backend Global Room");
        assert_eq!(global_view.player_count_text, "  4  ");
        assert_eq!(vbox_host.click_join(global_row), Some(global_room_addr));
        let f_join = vbox.process(&mut vbox_host);
        assert_eq!(f_join.drained_joins, vec![global_room_addr]);
    }

    // 6. 干净停机：步骤、空槽状态与端口释放全验
    client_backend.stop_lan_broadcaster();
    assert!(client_backend.lan_broadcaster.is_none());
    assert!(client_backend.stop_server_broker_handler());
    assert!(!client_backend.stop_server_broker_handler());
    assert!(client_backend.broker_rooms().is_none());
    host_backend.stop_lan_broadcaster();
    assert!(host_backend.lan_broadcaster.is_none());

    assert!(!client_backend.is_live_lan_running());
    assert!(!client_backend.is_live_broker_connected());
    assert!(client_backend.lan_rooms().is_none());
    assert!(client_backend.broker_rooms().is_none());

    // 两个 UDP 端口立刻可重绑，mock broker 线程立刻退出
    assert!(UdpSocket::bind(client_lan_addr).is_ok());
    assert!(UdpSocket::bind(host_lan_addr).is_ok());
    broker_thread.join().expect("mock broker clean shutdown");
}

#[cfg(all(target_os = "linux", target_env = "gnu", target_pointer_width = "64"))]
#[test]
fn broker_spawn_failure_panics_before_install() {
    use std::panic::{catch_unwind, AssertUnwindSafe};
    use std::process::Command;

    const CHILD: &str = "GW2_BROKER_SPAWN_TEST_CHILD";
    if std::env::var_os(CHILD).is_none() {
        let output = Command::new(std::env::current_exe().unwrap())
            .args(["--exact", "broker_spawn_failure_panics_before_install", "--nocapture"])
            .env(CHILD, "1")
            .env("RUST_MIN_STACK", "67108864")
            .env("RUST_BACKTRACE", "0")
            .output()
            .unwrap();
        let err = String::from_utf8_lossy(&output.stderr);
        assert!(output.status.success() && err.contains("spawn check passed"), "{err}");
        return;
    }

    // Restrict only the disposable child's next stack allocation. Leave room
    // for the handler and panic payload, but not another 64 MiB stack.
    let mut backend = GraphwarBackend::default();
    let addr = "127.0.0.1:0".parse().unwrap();
    let statm = std::fs::read_to_string("/proc/self/statm").unwrap();
    let pages = statm.split_whitespace().next().unwrap().parse::<u64>().unwrap();
    let mut limit = libc::rlimit { rlim_cur: 0, rlim_max: 0 };
    // SAFETY: both calls use a valid rlimit. Only the soft limit is lowered.
    unsafe {
        let page_size = libc::sysconf(libc::_SC_PAGESIZE);
        assert!(page_size > 0);
        assert_eq!(libc::getrlimit(libc::RLIMIT_AS, &mut limit), 0);
        limit.rlim_cur = limit.rlim_cur.min(pages * page_size as u64 + (16 << 20));
        assert_eq!(libc::setrlimit(libc::RLIMIT_AS, &limit), 0);
    }
    let control = thread::Builder::new().spawn(|| ()).unwrap_err();
    assert_eq!(control.raw_os_error(), Some(libc::EAGAIN));
    let panic = catch_unwind(AssertUnwindSafe(|| {
        backend.start_server_broker_handler_live(Some(addr))
    }))
    .unwrap_err();
    assert!(panic.downcast_ref::<String>().unwrap().starts_with("failed to spawn thread"));
    assert!(!backend.live_broker_running());
    assert_eq!(backend.live_broker_error(), None);
    eprintln!("spawn check passed");
}

#[test]
fn lan_default_start_live_on_ephemeral_port_and_broker_refused_port_are_graceful() {
    // 1. 默认 `GraphwarBackend::start_lan_broadcaster(0)` 走 [::]:0 + join_multicast_v6(ff02::1)
    //    绑定后由后端释放套接字。
    let mut backend = GraphwarBackend::default();
    let bound = backend
        .start_lan_broadcaster(0)
        .expect("ephemeral LAN bind must succeed in sandbox");
    assert!(bound.port() != 0);
    assert!(backend.is_live_lan_running());
    assert_eq!(backend.lan_rooms().unwrap().len(), 0);
    backend.stop_lan_broadcaster();
    assert!(backend.lan_broadcaster.is_none());
    assert!(UdpSocket::bind(bound).is_ok());
    assert!(!backend.is_live_lan_running());

    // 2. 连向已关闭的环回端口：后台线程优雅失败、记录 last_error、不 panic，stop_live 干净退出。
    let unused_listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let closed_addr = unused_listener.local_addr().unwrap();
    drop(unused_listener);

    let mut backend = GraphwarBackend::default();
    assert!(backend.start_server_broker_handler_live_with_timeout(closed_addr, Duration::from_millis(500)));
    assert!(
        poll_until(Duration::from_secs(2), || backend.live_broker_error().is_some()),
        "连向已关闭端口应在后台记录失败错误且不 panic"
    );
    assert!(!backend.is_live_broker_connected());
    assert!(backend.stop_server_broker_handler());
}

