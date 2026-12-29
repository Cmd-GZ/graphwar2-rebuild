//! Wave 3 Batch 3C cutover truth tests.
//!
//! Covers:
//! - Live `GraphwarLanBroadcasterV6` IPv4-mapped IPv6 sender preservation,
//!   ephemeral port synchronization, and `has_room_info` / `room_info` inspection
//! - Live `GraphwarBackend` LAN / Broker inspection helpers on loopback sockets
//! - End-to-end `RankIcon` chain: `GraphwarLocalPlayerManager::handle_player_info`
//!   feeding `campaign_level` -> `GraphwarEvent::RankRequest(66)` ->
//!   `GraphwarRankManager::set_rank(67)` -> `resolve_rank_icon`
//!   (`res://ranks/rank_<n>.svg` for humans vs `res://hats//no_hat.svg` for bots)
//! - Cutover retirement & recovered scene/remap/view-script integrity

use std::fs;
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr, TcpListener};
use std::path::Path;
use std::thread;
use std::time::{Duration, Instant};

use gw2_rebuild::_scaffold::protocol::Broadcast;
use gw2_rebuild::graphwar_backend::GraphwarBackend;
use gw2_rebuild::graphwar_lan_broadcaster_v6::{
    GraphwarLanBroadcasterV6, DEFAULT_BROADCAST_PORT,
};
use gw2_rebuild::_scaffold::re_meta::graphwar_local_player_manager::EVENT_RANK_REQUEST;
use gw2_rebuild::graphwar_local_player_manager::{GraphwarLocalPlayerManager, LocalPlayerProfile};
use gw2_rebuild::graphwar_mode_manager::{AxisMode, FunctionMode, TimeMode};
use gw2_rebuild::graphwar_rank_manager::GraphwarRankManager;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_setup_control::{
    resolve_rank_icon, EMPTY_RANK_FALLBACK_ICON_PATH,
};
use gw2_rebuild::graphwar_turn_manager::TurnMode;
use gw2_rebuild::_scaffold::turnstate::GameState;

fn sample_broadcast(name: &str, address: &str, players: u32, locked: bool) -> Broadcast {
    Broadcast {
        room_name: name.to_string(),
        game_state: GameState::Setup,
        current_player_count: players,
        address: address.parse().unwrap(),
        axis_mode: AxisMode::EveryUnit,
        function_mode: FunctionMode::NormalFunction,
        turn_mode: TurnMode::SequentialTurns,
        time_mode: TimeMode::Timer1m,
        locked,
    }
}

#[test]
fn lan_broadcaster_keeps_ipv4_mapped_keys_distinct_from_native_v4() {
    let mut lan = GraphwarLanBroadcasterV6::new(DEFAULT_BROADCAST_PORT);
    let now = Instant::now();
    let payload = sample_broadcast("Mapped Room", "0.0.0.0:17777", 2, false).to_json();

    // Dual-stack IPv6 sockets deliver IPv4 peers as ::ffff:a.b.c.d.
    let mapped_v6 = SocketAddr::new(
        IpAddr::V6(Ipv4Addr::new(127, 0, 0, 1).to_ipv6_mapped()),
        54321,
    );
    assert!(lan.ingest(mapped_v6, payload.as_bytes(), now));

    let expected_v4 = SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), 54321);
    assert!(lan.get_game_info(&expected_v4).is_none());
    let stored = lan.get_game_info(&mapped_v6).expect("original UDP sender key");
    assert_eq!(stored.room_name, "Mapped Room");
    assert_eq!(stored.address.to_string(), "[::ffff:127.0.0.1]:17777");

    // Native IPv6 sender must remain IPv6.
    let native_v6 = SocketAddr::new(
        IpAddr::V6(Ipv6Addr::new(0xfe80, 0, 0, 0, 0, 0, 0, 1)),
        54322,
    );
    let payload_v6 = sample_broadcast("V6 Room", "[::]:18888", 1, true).to_json();
    assert!(lan.ingest(native_v6, payload_v6.as_bytes(), now));
    let stored_v6 = lan.get_game_info(&native_v6).expect("native v6 key kept");
    assert_eq!(stored_v6.address.to_string(), "[fe80::1]:18888");
}

#[test]
fn lan_broadcaster_ephemeral_port_sync_and_room_info_accessors() {
    let loopback_ephemeral = SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), 0);
    let mut lan = GraphwarLanBroadcasterV6::new(0);

    assert!(!lan.has_room_info());
    assert!(lan.room_info().is_none());

    let info = sample_broadcast("Loopback LAN", "0.0.0.0:19001", 3, false);
    lan.publish(info, 19001);
    assert!(lan.has_room_info());
    assert_eq!(
        lan.room_info().map(|b| b.room_name.as_str()),
        Some("Loopback LAN")
    );

    lan.start_on(loopback_ephemeral, loopback_ephemeral).expect("bind ephemeral loopback UDP");
    let bound = lan.local_addr().expect("bound local addr");
    assert_ne!(bound.port(), 0);
    assert_eq!(lan.group.port(), bound.port());

    let deadline = Instant::now() + Duration::from_secs(2);
    let mut sent = false;
    while Instant::now() < deadline && lan.rooms.is_empty() {
        sent |= lan.process_observed().broadcast_sent;
        thread::sleep(Duration::from_millis(10));
    }
    assert!(sent);
    assert_eq!(lan.rooms.len(), 1);
    let (_, room) = lan.get_all_games().next().expect("ingested self room");
    assert_eq!(room.room_name, "Loopback LAN");
    assert_eq!(room.address.to_string(), "127.0.0.1:19001");

    lan.clear_room_info();
    assert!(!lan.has_room_info());
    assert!(lan.room_info().is_none());
    drop(lan);
}

#[test]
fn backend_live_lan_and_broker_accessors_reflect_lifecycle() {
    let mut backend = GraphwarBackend::default();
    assert!(!backend.live_lan_has_room_info());
    assert_eq!(backend.live_lan_packets_received(), 0);
    assert_eq!(backend.live_lan_broadcasts_sent(), 0);
    assert!(!backend.live_broker_running());

    let ephem = SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), 0);
    backend
        .start_lan_broadcaster_live_with_addrs(ephem, ephem)
        .expect("start live LAN broadcaster");
    assert!(!backend.live_lan_has_room_info());

    let b = sample_broadcast("Backend Room", "0.0.0.0:19111", 1, false);
    assert!(backend.set_live_lan_room_info(b, 19111));
    assert!(backend.live_lan_has_room_info());

    let deadline = Instant::now() + Duration::from_secs(2);
    while Instant::now() < deadline && backend.live_lan_packets_received() == 0 {
        backend.process(|_, _| unreachable!(), |_, _| unreachable!());
        thread::sleep(Duration::from_millis(10));
    }
    assert!(backend.live_lan_broadcasts_sent() >= 1);
    assert!(backend.live_lan_packets_received() >= 1);

    // Start live broker against a real loopback listener.
    let listener = TcpListener::bind("127.0.0.1:0").expect("bind fake broker");
    let broker_addr = listener.local_addr().expect("broker addr");
    backend.start_server_broker_handler_live(Some(broker_addr));
    assert!(backend.live_broker_running());

    backend.stop_server_broker_handler();
    assert!(!backend.live_broker_running());

    backend.stop_lan_broadcaster();
    assert!(!backend.live_lan_has_room_info());
}

#[test]
fn rank_icon_chain_maps_campaign_level_through_local_player_and_rank_manager() {
    let mut local_mgr = GraphwarLocalPlayerManager::standalone(LocalPlayerProfile {
        name: "Alice".to_string(),
        skin: "black_circle".to_string(),
        face: "happy".to_string(),
        hat: "no_hat".to_string(),
    });
    local_mgr.handle_connected_to_server(&GraphwarEvent::ConnectedToServer(
        ge::ConnectedToServerEvent { connection_id: 1 },
    ));
    local_mgr.standalone_player_info(
        &GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent { player_id: 10, connection_id: 1 }), || Some(7),
    );
    let rank_req = local_mgr.take_requests().into_iter().find_map(|r| match r {
        GraphwarEvent::RankRequest(ge::RankRequestEvent { rank, entity_id }) => Some((entity_id, rank)),
        _ => None,
    }).expect("missing RankRequest");
    assert_eq!(EVENT_RANK_REQUEST, 66);
    assert_eq!(rank_req, (10, Some(7)));

    // Apply RankInfo(67) to GraphwarRankManager.
    let mut rank_mgr = GraphwarRankManager::default();
    rank_mgr.set_rank(rank_req.0, rank_req.1);
    assert_eq!(rank_mgr.ranks.get(&10).copied(), Some(7));

    // Human player gets res://ranks/rank_7.svg; bot (no rank) falls back to no_hat.svg.
    let human_icon = resolve_rank_icon(rank_mgr.ranks.get(&10).copied(), |r| {
        Some(format!("res://ranks/rank_{r}.svg"))
    });
    assert_eq!(human_icon, "res://ranks/rank_7.svg");

    let bot_icon = resolve_rank_icon(rank_mgr.ranks.get(&99).copied(), |r| {
        Some(format!("res://ranks/rank_{r}.svg"))
    });
    assert_eq!(bot_icon, EMPTY_RANK_FALLBACK_ICON_PATH);
    assert_eq!(EMPTY_RANK_FALLBACK_ICON_PATH, "res://hats//no_hat.svg");
}

#[test]
fn wave3c_retired_imitations_removed_and_recovered_assets_intact() {
    let re_root = Path::new(env!("CARGO_MANIFEST_DIR"));
    let root = gw2_re::repo_root();

    // 6 retired GDScript imitations + .uid + dead replay_index + dead lan_v6_class.
    let retired = [
        "client/src/screens/lan_lobby.gd",
        "client/src/screens/lan_lobby.gd.uid",
        "client/src/screens/replay_lobby.gd",
        "client/src/screens/replay_lobby.gd.uid",
        "client/src/screens/game_setup.gd",
        "client/src/screens/game_setup.gd.uid",
        "client/src/screens/chat_pop_up.gd",
        "client/src/screens/chat_pop_up.gd.uid",
        "client/src/net/discovery.gd",
        "client/src/net/broker.gd",
        "client/src/app/replay_index.gd",
        "client/src/app/replay_index.gd.uid",
        "src/_scaffold/lan_v6_class.rs",
    ];
    for rel in retired {
        assert!(
            !root.join(rel).exists(),
            "retired Wave 3C file must not exist: {rel}"
        );
    }

    // Wave 4 Slice 3A retired play_screen.gd and replay_meta_class.rs as well.
    assert!(!root.join("src/_scaffold/replay_meta_class.rs").exists());
    assert!(!root.join("client/src/screens/play_screen.gd").exists());

    // Recovered entry scenes match recovered-src verbatim and have .tscn.remap entries.
    for scene in [
        "game_room_entry.tscn",
        "team1_entry.tscn",
        "team2_entry.tscn",
        "replay_entry.tscn",
    ] {
        let recovered = fs::read_to_string(re_root.join("recovered-src").join(scene))
            .unwrap_or_else(|e| panic!("read recovered-src/{scene}: {e}"));
        let client_scene = fs::read_to_string(root.join("client/scenes/screens").join(scene))
            .unwrap_or_else(|e| panic!("read client/scenes/screens/{scene}: {e}"));
        assert_eq!(
            client_scene, recovered,
            "client/scenes/screens/{scene} must match recovered-src/{scene}"
        );

        let remap_path = root.join("client").join(format!("{scene}.remap"));
        let remap = fs::read_to_string(&remap_path)
            .unwrap_or_else(|e| panic!("read {}: {e}", remap_path.display()));
        assert!(
            remap.contains(&format!("path=\"res://scenes/screens/{scene}\"")),
            "{} must remap to res://scenes/screens/{scene}",
            remap_path.display()
        );
    }

    // Recovered view scripts & root symlinks.
    for view in ["GameSetupPlayerEntry.gd", "SoldierIconMarginContainer.gd"] {
        let recovered = fs::read_to_string(re_root.join("recovered-src").join(view))
            .unwrap_or_else(|e| panic!("read recovered-src/{view}: {e}"));
        let copied = fs::read_to_string(root.join("client/src/views").join(view))
            .unwrap_or_else(|e| panic!("read client/src/views/{view}: {e}"));
        assert_eq!(copied, recovered, "client/src/views/{view} mismatch");
        assert!(
            root.join("client").join(view).exists(),
            "client/{view} link missing"
        );
    }

    // Required .svg.import remaps for recovered setup/entry scenes.
    for icon in [
        "x.svg.import",
        "plus.svg.import",
        "minus.svg.import",
        "empty_soldier.svg.import",
    ] {
        assert!(
            root.join("client").join(icon).exists(),
            "missing client/{icon}"
        );
    }

    // Wave 4 Slice 3B retired the final GDScript client shell (`app.gd` and `main.gd`).
    for rel in ["client/src/app/app.gd", "client/src/main.gd"] {
        assert!(
            !root.join(rel).exists(),
            "retired Wave 4 Slice 3B shell script must not exist: {rel}"
        );
    }
}
