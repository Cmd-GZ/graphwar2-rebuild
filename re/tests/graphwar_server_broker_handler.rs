//! Global 房间表和真实回环连接。入口地址由两端原版执行确定，见
//! `tools/broker_lifetime_oracle.py`、`tools/room_lookup_oracle.py`。

use gw2_rebuild::_scaffold::{self, protocol};
use gw2_rebuild::graphwar_backend::GraphwarBackend;
use gw2_rebuild::_scaffold::re_meta::graphwar_server_broker_handler::{
    function_named, BACKEND_OFFSET, BUCKET_STRIDE, FUNCTIONS, LOC_PROCESS, LOC_STOP,
    LOC_THREAD_BODY, MODULE_PATH, TIME_PROBE_THRESHOLD_SECS, TYPE_NAME,
};
use gw2_rebuild::graphwar_server_broker_handler::*;
use std::io::Read;
use std::net::{SocketAddr, TcpListener};
use std::time::{Duration, Instant};

fn addr(s: &str) -> SocketAddr {
    s.parse().unwrap()
}

fn info_event(address: &str, name: &str) -> String {
    _scaffold::broker::game_info_event(&protocol::Broadcast {
        room_name: name.into(),
        game_state: gw2_rebuild::_scaffold::turnstate::GameState::Setup,
        current_player_count: 2,
        address: address.parse().unwrap(),
        axis_mode: gw2_rebuild::graphwar_mode_manager::AxisMode::EveryUnit,
        function_mode: gw2_rebuild::graphwar_mode_manager::FunctionMode::NormalFunction,
        turn_mode: gw2_rebuild::graphwar_turn_manager::TurnMode::SequentialTurns,
        time_mode: gw2_rebuild::graphwar_mode_manager::TimeMode::Timer1m,
        locked: false,
    })
}

#[test]
fn six_functions_with_independent_x86_evidence() {
    assert_eq!(FUNCTIONS.len(), 6);
    let addresses: Vec<_> = FUNCTIONS.iter().map(|f| f.3.unwrap()).collect();
    assert_eq!(
        addresses,
        [0x458030, 0x4585e0, 0x4586d0, 0x4587f0, 0x4588d0, 0x437ce0]
    );
    assert_eq!(function_named("process").unwrap().4, Some(2560));
    assert!(function_named("nope").is_none());
}

// Keep process creation out of the test binary that checks immediate UDP rebinding.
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
    let control = std::thread::Builder::new().spawn(|| ()).unwrap_err();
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
fn start_stop_and_first_frame() {
    let mut backend = GraphwarBackend::default();
    assert!(!backend.live_broker_running());
    backend.stop_server_broker_handler();
    assert!(!backend.live_broker_running());
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    listener.set_nonblocking(true).unwrap();
    let addr = listener.local_addr().unwrap();
    assert!(backend.start_server_broker_handler_live(Some(addr)));
    assert!(!backend.start_server_broker_handler_live(Some(addr)));
    let deadline = Instant::now() + Duration::from_secs(3);
    while !backend.is_live_broker_connected() {
        assert!(
            Instant::now() < deadline,
            "{:?}",
            backend.live_broker_error()
        );
        std::thread::sleep(Duration::from_millis(5));
    }
    let (mut stream, _) = listener.accept().unwrap();
    stream.set_nonblocking(false).unwrap();
    stream
        .set_read_timeout(Some(Duration::from_secs(2)))
        .unwrap();
    let mut hdr = [0; 2];
    stream.read_exact(&mut hdr).unwrap();
    let mut data = vec![0; usize::from(u16::from_be_bytes(hdr))];
    stream.read_exact(&mut data).unwrap();
    let expected = format!(
        r#"{{"VersionInfo":{{"version":"2.0.60","system":"{}"}}}}"#,
        std::env::consts::OS
    );
    assert_eq!(data, expected.as_bytes());
    assert!(backend.live_broker_running());
    backend.stop_server_broker_handler();
    assert!(!backend.live_broker_running());
    assert_eq!(
        stream.read(&mut hdr).unwrap(),
        0,
        "EOF immediately after the first frame"
    );
    assert!(matches!(listener.accept(), Err(e) if e.kind() == std::io::ErrorKind::WouldBlock));
}

#[test]
fn table_keyed_by_room_address() {
    let mut h = GraphwarServerBrokerHandler::new();
    assert_eq!(
        h.apply_event(&info_event("[::1]:35245", "A")),
        Some(Applied::Inserted)
    );
    assert_eq!(h.len(), 1);
    assert_eq!(
        h.get_game_info(&addr("[::1]:35245")).unwrap().room_name,
        "A"
    );
    // 同一地址再来 ⇒ 覆盖
    assert_eq!(
        h.apply_event(&info_event("[::1]:35245", "B")),
        Some(Applied::Inserted)
    );
    assert_eq!(h.len(), 1);
    assert_eq!(
        h.get_game_info(&addr("[::1]:35245")).unwrap().room_name,
        "B"
    );
    // 不同地址 ⇒ 两条
    assert_eq!(
        h.apply_event(&info_event("[::1]:35246", "C")),
        Some(Applied::Inserted)
    );
    assert_eq!(h.len(), 2);
    assert!(h.get_game_info(&addr("[::1]:9")).is_none());
}

#[test]
fn removed_deletes() {
    let mut h = GraphwarServerBrokerHandler::new();
    h.apply_event(&info_event("[::1]:35245", "A"));
    assert_eq!(
        h.apply_event(&_scaffold::broker::game_removed_event("[::1]:35245")),
        Some(Applied::Removed)
    );
    assert!(h.is_empty());
    // 删不存在 ⇒ Some(false)
    assert_eq!(
        h.apply_event(&_scaffold::broker::game_removed_event("[::1]:35245")),
        Some(Applied::NotFound)
    );
    // 地址非法 ⇒ 记一笔，不算事件
    assert_eq!(
        h.apply_event(&info_event("[::1]:1", "X").replace("[::1]:1", "nope")),
        None
    );
    assert!(h.is_empty());
}

#[test]
fn room_mutations_are_distinct_from_unexpected_events() {
    let mut h = GraphwarServerBrokerHandler::new();
    let evs = vec![
        info_event("[::1]:1", "A"),
        info_event("[::1]:2", "B"),
        "{\"TickRequest\":{}}".to_string(),
        _scaffold::broker::game_removed_event("[::1]:1"),
    ];
    assert_eq!(
        evs.iter()
            .filter_map(|s| h.apply_event(s))
            .collect::<Vec<_>>(),
        [
            Applied::Inserted,
            Applied::Inserted,
            Applied::Unexpected,
            Applied::Removed
        ]
    );
    assert_eq!(h.len(), 1);
    assert!(h.get_game_info(&addr("[::1]:2")).is_some());
}

#[test]
fn time_probe_threshold() {
    // 0x3f747ae147ae147b 的 f64 就是 0.005
    assert_eq!(TIME_PROBE_THRESHOLD_SECS.to_bits(), 0x3f747ae147ae147b);
}

#[test]
fn trace_constants() {
    assert_eq!(MODULE_PATH, "graphwarrust::graphwar_server_broker_handler");
    assert_eq!(TYPE_NAME, "GraphwarServerBrokerHandler");
    assert_eq!(BACKEND_OFFSET, 0x228, "docs/09 §11.5 的那个槽");
    assert_eq!(BUCKET_STRIDE, 0x68, "Global 表不含 LAN 的 Instant");
    assert_eq!(LOC_STOP, ("src/graphwar_server_broker_handler.rs", 90, 52));
    assert_eq!(LOC_PROCESS.1, 98);
    assert_eq!(LOC_THREAD_BODY.1, 60);
}
