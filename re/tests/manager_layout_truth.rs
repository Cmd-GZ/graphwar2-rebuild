//! Layout truth tests for all 22 client managers (in `GraphwarGameClient::new` registration
//! order), the 3 additional server/recorder container managers, and core non-GDExtension structs.
//!
//! Compares `size_of::<M>()` and `size_of::<RefCell<M>>()` directly against the original Linux
//! x86-64 / Android arm64 binary measurements in `re/fixtures/manager_constructor_truth.jsonl`
//! and `re/fixtures/server_connection_truth.jsonl`, without padding or feature-gated struct bloat.
//! Runs identically with and without `--features gdext-bindings` and `--features player-build`.

use std::cell::RefCell;
use std::mem::{align_of, offset_of, size_of};
use std::net::{TcpListener, TcpStream};

use serde::Deserialize;

use gw2_rebuild::function_history_recorder::FunctionHistoryRecorder;
use gw2_rebuild::graphwar_backend::GraphwarBackend;
use gw2_rebuild::graphwar_ban_list::GraphwarBanList;
use gw2_rebuild::graphwar_client_connection_handler::GraphwarClientConnectionHandler;
use gw2_rebuild::graphwar_color_manager::GraphwarColorManager;
use gw2_rebuild::graphwar_computer_player_manager::GraphwarComputerPlayerManager;
use gw2_rebuild::graphwar_effect_manager::GraphwarEffectManager;
use gw2_rebuild::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::graphwar_function_evolutionator::GraphwarFunctionEvolutionator;
use gw2_rebuild::graphwar_function_manager::GraphwarFunctionManager;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_game_recorder::GraphwarGameRecorder;
use gw2_rebuild::graphwar_game_server::GraphwarGameServer;
use gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager;
use gw2_rebuild::graphwar_graphics_manager::GraphwarGraphicsManager;
use gw2_rebuild::graphwar_level_manager::GraphwarLevelManager;
use gw2_rebuild::graphwar_life_manager::GraphwarLifeManager;
use gw2_rebuild::graphwar_local_player_manager::GraphwarLocalPlayerManager;
use gw2_rebuild::graphwar_mode_manager::GraphwarModeManager;
use gw2_rebuild::graphwar_module_container::GraphwarModuleContainer;
use gw2_rebuild::graphwar_name_manager::GraphwarNameManager;
use gw2_rebuild::graphwar_obstacle_manager::GraphwarObstacleManager;
use gw2_rebuild::graphwar_plane_pos_manager::GraphwarPlanePosManager;
use gw2_rebuild::graphwar_player_config::GraphwarPlayerConfig;
use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
use gw2_rebuild::graphwar_rank_manager::GraphwarRankManager;
use gw2_rebuild::graphwar_replay_player::GraphwarReplayPlayer;
use gw2_rebuild::graphwar_server_connection_handler::GraphwarServerConnectionHandler;
use gw2_rebuild::graphwar_soldier_manager::GraphwarSoldierManager;
use gw2_rebuild::graphwar_target_manager::GraphwarTargetManager;
use gw2_rebuild::graphwar_team_manager::GraphwarTeamManager;
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use gw2_rebuild::graphwar_turn_manager::GraphwarTurnManager;

/// Original Linux x86-64 / Android arm64 `size_of::<RefCell<M>>()` table for the 22 client
/// managers in `GraphwarGameClient::new` registration order (`re/docs/02-module-map.md` §4).
const ORIGINAL_CLIENT_REFCELL_SIZES: [usize; 22] = [
    80, 120, 72, 80, 80, 32, 304, 40, 80, 40, 80, 88, 40, 80, 40, 176, 80, 80, 56, 80, 128, 80,
];

#[derive(Deserialize)]
struct ManagerTruthRow {
    name: String,
    size: usize,
    offsets: [Option<usize>; 3],
}

#[derive(Deserialize)]
struct ServerSlotRow {
    op: String,
    name: Option<String>,
    size: Option<usize>,
    offsets: Option<[Option<usize>; 3]>,
}

struct MeasuredSlot {
    name: &'static str,
    inner_size: usize,
    refcell_size: usize,
    align: usize,
}

fn measure<M>() -> (usize, usize, usize) {
    (size_of::<M>(), size_of::<RefCell<M>>(), align_of::<M>())
}

fn client_manager_truth_rows() -> Vec<ManagerTruthRow> {
    include_str!("../fixtures/manager_constructor_truth.jsonl")
        .lines()
        .map(|line| serde_json::from_str(line).expect("parse manager_constructor_truth row"))
        .collect()
}

#[test]
#[cfg(target_pointer_width = "64")]
fn all_22_client_managers_match_original_size_and_refcell_size() {
    let truth = client_manager_truth_rows();
    assert_eq!(truth.len(), 22);
    assert_eq!(ORIGINAL_CLIENT_REFCELL_SIZES.len(), 22);

    macro_rules! slot {
        ($name:literal, $ty:ty) => {{
            let (inner_size, refcell_size, align) = measure::<$ty>();
            MeasuredSlot {
                name: $name,
                inner_size,
                refcell_size,
                align,
            }
        }};
    }

    let measured = [
        slot!("GraphwarTickHandler", GraphwarTickHandler),
        slot!("GraphwarClientConnectionHandler", GraphwarClientConnectionHandler<TcpStream>),
        slot!("GraphwarLocalPlayerManager", GraphwarLocalPlayerManager),
        slot!("GraphwarPlayerManager", GraphwarPlayerManager),
        slot!("GraphwarSoldierManager", GraphwarSoldierManager),
        slot!("GraphwarPlanePosManager", GraphwarPlanePosManager),
        slot!("GraphwarGameStateManager", GraphwarGameStateManager),
        slot!("GraphwarFunctionManager", GraphwarFunctionManager),
        slot!("GraphwarTargetManager", GraphwarTargetManager),
        slot!("GraphwarTeamManager", GraphwarTeamManager),
        slot!("GraphwarLifeManager", GraphwarLifeManager),
        slot!("GraphwarObstacleManager", GraphwarObstacleManager),
        slot!("GraphwarTurnManager", GraphwarTurnManager),
        slot!("GraphwarEffectManager", GraphwarEffectManager),
        slot!("GraphwarModeManager", GraphwarModeManager),
        slot!("GraphwarGraphicsManager", GraphwarGraphicsManager),
        slot!("GraphwarEntityEffectManager", GraphwarEntityEffectManager),
        slot!("GraphwarComputerPlayerManager", GraphwarComputerPlayerManager),
        slot!("FunctionHistoryRecorder", FunctionHistoryRecorder),
        slot!("GraphwarNameManager", GraphwarNameManager),
        slot!("GraphwarColorManager", GraphwarColorManager),
        slot!("GraphwarRankManager", GraphwarRankManager),
    ];

    for (idx, ((row, got), &orig_refcell)) in truth
        .iter()
        .zip(measured.iter())
        .zip(ORIGINAL_CLIENT_REFCELL_SIZES.iter())
        .enumerate()
    {
        let slot_num = idx + 1;
        assert_eq!(got.name, row.name, "slot #{slot_num} registration order mismatch");
        assert_eq!(
            row.size + size_of::<isize>(),
            orig_refcell,
            "slot #{slot_num} ({}) fixture size + RefCell borrow word != reference table",
            row.name
        );
        assert_eq!(
            got.inner_size, row.size,
            "slot #{slot_num} ({}): size_of::<M>() got {} != original {}",
            got.name, got.inner_size, row.size
        );
        assert_eq!(
            got.refcell_size, orig_refcell,
            "slot #{slot_num} ({}): size_of::<RefCell<M>>() got {} != original {}",
            got.name, got.refcell_size, orig_refcell
        );
        assert_eq!(
            got.align, 8,
            "slot #{slot_num} ({}): expected 8-byte alignment",
            got.name
        );
    }

    // Verify every measured concrete type is actually the type registered in `GraphwarGameClient::new`.
    let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    let modules = client.modules.borrow();
    assert_eq!(modules.len(), 22);
    macro_rules! assert_registered {
        ($($ty:ty),+ $(,)?) => {
            $(assert!(
                modules.get_module::<$ty>().is_some(),
                "missing live registered module {}",
                std::any::type_name::<$ty>()
            );)+
        };
    }
    assert_registered!(
        GraphwarTickHandler,
        GraphwarClientConnectionHandler<TcpStream>,
        GraphwarLocalPlayerManager,
        GraphwarPlayerManager,
        GraphwarSoldierManager,
        GraphwarPlanePosManager,
        GraphwarGameStateManager,
        GraphwarFunctionManager,
        GraphwarTargetManager,
        GraphwarTeamManager,
        GraphwarLifeManager,
        GraphwarObstacleManager,
        GraphwarTurnManager,
        GraphwarEffectManager,
        GraphwarModeManager,
        GraphwarGraphicsManager,
        GraphwarEntityEffectManager,
        GraphwarComputerPlayerManager,
        FunctionHistoryRecorder,
        GraphwarNameManager,
        GraphwarColorManager,
        GraphwarRankManager,
    );
}

#[test]
#[cfg(target_pointer_width = "64")]
fn client_manager_public_handle_offsets_match_constructor_truth() {
    let truth = client_manager_truth_rows();
    let by_name = |name: &str| -> [Option<usize>; 3] {
        truth
            .iter()
            .find(|r| r.name == name)
            .unwrap_or_else(|| panic!("missing truth row for {name}"))
            .offsets
    };

    // Slot #02: GraphwarClientConnectionHandler<TcpStream>
    assert_eq!(
        [
            Some(offset_of!(GraphwarClientConnectionHandler<TcpStream>, weak_self)),
            Some(offset_of!(GraphwarClientConnectionHandler<TcpStream>, event_queue)),
            Some(offset_of!(GraphwarClientConnectionHandler<TcpStream>, modules)),
        ],
        by_name("GraphwarClientConnectionHandler")
    );
    // Slot #06: GraphwarPlanePosManager (no container Weak)
    assert_eq!(
        [
            Some(offset_of!(GraphwarPlanePosManager, self_weak)),
            Some(offset_of!(GraphwarPlanePosManager, event_queue)),
            None,
        ],
        by_name("GraphwarPlanePosManager")
    );
    // Slot #08: GraphwarFunctionManager
    assert_eq!(
        [
            Some(offset_of!(GraphwarFunctionManager, self_weak)),
            Some(offset_of!(GraphwarFunctionManager, event_queue)),
            Some(offset_of!(GraphwarFunctionManager, container)),
        ],
        by_name("GraphwarFunctionManager")
    );
    // Slot #10: GraphwarTeamManager
    assert_eq!(
        [
            Some(offset_of!(GraphwarTeamManager, self_weak)),
            Some(offset_of!(GraphwarTeamManager, event_queue)),
            Some(offset_of!(GraphwarTeamManager, container)),
        ],
        by_name("GraphwarTeamManager")
    );
    // Slot #11: GraphwarLifeManager (no container Weak)
    assert_eq!(
        [
            Some(offset_of!(GraphwarLifeManager, self_weak)),
            Some(offset_of!(GraphwarLifeManager, event_queue)),
            None,
        ],
        by_name("GraphwarLifeManager")
    );
    // Slot #12: GraphwarObstacleManager
    assert_eq!(
        [
            Some(offset_of!(GraphwarObstacleManager, self_weak)),
            Some(offset_of!(GraphwarObstacleManager, event_queue)),
            Some(offset_of!(GraphwarObstacleManager, container)),
        ],
        by_name("GraphwarObstacleManager")
    );
    // Slot #13: GraphwarTurnManager
    assert_eq!(
        [
            Some(offset_of!(GraphwarTurnManager, self_weak)),
            Some(offset_of!(GraphwarTurnManager, event_queue)),
            Some(offset_of!(GraphwarTurnManager, container)),
        ],
        by_name("GraphwarTurnManager")
    );
    // Slot #15: GraphwarModeManager
    assert_eq!(
        [
            Some(offset_of!(GraphwarModeManager, self_weak)),
            Some(offset_of!(GraphwarModeManager, event_queue)),
            Some(offset_of!(GraphwarModeManager, container)),
        ],
        by_name("GraphwarModeManager")
    );
}

#[test]
#[cfg(target_pointer_width = "64")]
fn server_and_recorder_container_managers_match_original_layout() {
    let server_rows: Vec<ServerSlotRow> = include_str!("../fixtures/server_connection_truth.jsonl")
        .lines()
        .map(|line| serde_json::from_str(line).expect("parse server_connection_truth row"))
        .filter(|row: &ServerSlotRow| row.op == "add")
        .collect();
    assert_eq!(server_rows.len(), 20);

    let find_server = |name: &str| -> &ServerSlotRow {
        server_rows
            .iter()
            .find(|r| r.name.as_deref() == Some(name))
            .unwrap_or_else(|| panic!("missing server slot {name}"))
    };

    // Server slot #02: GraphwarBanList (96 B / RefCell 104 B)
    let ban = find_server("GraphwarBanList");
    assert_eq!(size_of::<GraphwarBanList>(), ban.size.unwrap());
    assert_eq!(size_of::<RefCell<GraphwarBanList>>(), ban.size.unwrap() + 8);

    // Server slot #03: GraphwarServerConnectionHandler<TcpListener> (128 B / RefCell 136 B)
    let srv_conn = find_server("GraphwarServerConnectionHandler");
    assert_eq!(
        size_of::<GraphwarServerConnectionHandler<TcpListener>>(),
        srv_conn.size.unwrap()
    );
    assert_eq!(
        size_of::<RefCell<GraphwarServerConnectionHandler<TcpListener>>>(),
        srv_conn.size.unwrap() + 8
    );
    assert_eq!(
        [
            Some(offset_of!(GraphwarServerConnectionHandler<TcpListener>, weak_self)),
            Some(offset_of!(GraphwarServerConnectionHandler<TcpListener>, event_queue)),
            Some(offset_of!(GraphwarServerConnectionHandler<TcpListener>, modules)),
        ],
        srv_conn.offsets.unwrap()
    );

    // Optional live match recorder registered by `GraphwarGameClient::start_game_recorder`:
    // GraphwarGameRecorder (56 B / RefCell 64 B).
    assert_eq!(size_of::<GraphwarGameRecorder>(), 56);
    assert_eq!(size_of::<RefCell<GraphwarGameRecorder>>(), 64);
}

#[test]
#[cfg(target_pointer_width = "64")]
fn core_non_gdext_structs_have_exact_or_documented_layouts_and_zero_diagnostic_bloat() {
    // Core container & event infrastructure (exact original sizes on 64-bit Linux):
    assert_eq!(size_of::<GraphwarModuleContainer>(), 48);
    assert_eq!(size_of::<GraphwarEventQueue>(), 64);
    assert_eq!(size_of::<GraphwarEventHandler>(), 56);
    assert_eq!(size_of::<GraphwarGameClient>(), 72);
    assert_eq!(offset_of!(GraphwarGameClient, event_queue), 0);
    assert_eq!(offset_of!(GraphwarGameClient, event_handler), 8);
    assert_eq!(offset_of!(GraphwarGameClient, modules), 64);

    // Session & gameplay core types (exact original sizes on 64-bit Linux):
    assert_eq!(size_of::<GraphwarReplayPlayer>(), 96);
    assert_eq!(size_of::<GraphwarGameServer>(), 128);
    assert_eq!(size_of::<Option<GraphwarGameServer>>(), 128);
    assert_eq!(size_of::<GraphwarPlayerConfig>(), 176);
    assert_eq!(size_of::<GraphwarLevelManager>(), 48);
    assert_eq!(size_of::<GraphwarFunctionEvolutionator>(), 96);

    // GraphwarBackend:
    // Linux 2.0.60 root init and process observations are documented in §102.1 and §156.
    let orig_backend_size = if cfg!(windows) { 616 } else { 608 };
    assert_eq!(size_of::<GraphwarBackend>(), orig_backend_size);
    #[cfg(all(target_os = "linux", target_arch = "x86_64"))]
    {
        assert_eq!(offset_of!(GraphwarBackend, replay), 0);
        assert_eq!(offset_of!(GraphwarBackend, server), 0x60);
        assert_eq!(offset_of!(GraphwarBackend, function_text), 0xe0);
        assert_eq!(offset_of!(GraphwarBackend, room_name), 0xf8);
        assert_eq!(offset_of!(GraphwarBackend, lan_broadcaster), 0x110);
        assert_eq!(offset_of!(GraphwarBackend, player_config), 0x1d0);
        assert_eq!(offset_of!(GraphwarBackend, subscriptions), 0x1d8);
        assert_eq!(offset_of!(GraphwarBackend, client), 0x1e0);
        assert_eq!(offset_of!(GraphwarBackend, broker), 0x228);
    }
}

#[test]
#[cfg(not(feature = "player-build"))]
fn backend_sidecar_diagnostics_isolate_instances_and_clean_up_on_drop() {
    let mut a = GraphwarBackend::default();
    let b = GraphwarBackend::default();

    assert_eq!(a.live_lan_packets_received(), 0);
    assert_eq!(a.live_lan_broadcasts_sent(), 0);
    assert_eq!(a.live_broker_error(), None);
    assert_eq!(a.live_broker_unexpected(), 0);
    assert_eq!(a.live_broker_disconnects(), 0);

    // Stopping without starting keeps sidecar clean.
    a.stop_lan_broadcaster();
    assert!(!a.live_broker_running());
    a.stop_server_broker_handler();
    assert!(!a.live_broker_running());

    // Starting a LAN broadcaster on loopback records diagnostics only on `a`, not `b`.
    let _addr = a
        .start_lan_broadcaster_live_with_addrs(
            "[::1]:0".parse().unwrap(),
            "[::1]:0".parse().unwrap(),
        )
        .expect("bind loopback LAN broadcaster");
    assert_eq!(b.live_lan_packets_received(), 0);
    assert_eq!(b.live_lan_broadcasts_sent(), 0);

    a.stop_lan_broadcaster();
    assert_eq!(a.live_lan_packets_received(), 0);
    assert_eq!(a.live_lan_broadcasts_sent(), 0);

    // Dropping both instances removes their sidecar entries cleanly without panic.
    drop(a);
    drop(b);
}
