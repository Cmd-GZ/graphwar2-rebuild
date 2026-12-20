//! Wave K + L Track 1 lifecycle truth suite for `LiveGameClient` session ownership,
//! sidecar isolation/cleanup, reconnect resubscription, replay rewind, live connection_id
//! querying, and campaign save guards.
//!
//! Compiles and passes in BOTH `default` (`not(player-build)`) and
//! `--no-default-features --features player-build`.

use std::cell::RefCell;
use std::collections::BTreeMap;
use std::net::{Ipv4Addr, SocketAddr, TcpStream};
use std::rc::Rc;
use std::time::{Duration, Instant};

use gw2_rebuild::function_history_recorder::FunctionHistoryRecorder;
use gw2_rebuild::graphwar_backend::GraphwarBackend;
use gw2_rebuild::graphwar_campaign_control::{
    CampaignFileAccess, CampaignFileMode, CampaignLevelNodes, GraphwarCampaignControl,
    CAMPAIGN_SAVE_PATH,
};
use gw2_rebuild::graphwar_client_connection_handler::GraphwarClientConnectionHandler;
use gw2_rebuild::graphwar_computer_player_manager::ComputerPlayers;
use gw2_rebuild::graphwar_effect_manager::EffectType;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_game_client::live_runtime::{LiveClientMode, LiveGameClient};
#[cfg(not(feature = "player-build"))]
use gw2_rebuild::graphwar_game_client::live_runtime::live_client_diag_entry_count;
use gw2_rebuild::graphwar_game_recorder::EventInfo;
use gw2_rebuild::_scaffold::server_clock::ServerThreadConfig;
use gw2_rebuild::graphwar_game_server::GraphwarGameServer;
use gw2_rebuild::graphwar_game_state_manager::{GraphwarGameState, GraphwarGameStateManager};
use gw2_rebuild::graphwar_local_player_manager::{GraphwarLocalPlayerManager, LocalPlayerProfile};
use gw2_rebuild::graphwar_obstacle_manager::GraphwarObstacleManager;
use gw2_rebuild::graphwar_player_config::GraphwarPlayerConfig;
use gw2_rebuild::graphwar_root_node::{
    process_button_pressed, process_game_state_transition, AppMode, ButtonCommand, CommandBusHost,
    GameStateTransitionHost, GraphwarRootNode, RootControlState, Screen,
};
use gw2_rebuild::graphwar_team_manager::GraphwarTeam;
use gw2_rebuild::graphwar_turn_manager::TurnMode;
use gw2_rebuild::turnstate::GameState;

fn make_seed(v: u64) -> [u8; 32] {
    let mut seed = [0u8; 32];
    seed[..8].copy_from_slice(&v.to_le_bytes());
    seed[8..16].copy_from_slice(&v.wrapping_mul(0x9e37_79b9_7f4a_7c15).to_le_bytes());
    seed
}

fn test_profile(name: &str) -> LocalPlayerProfile {
    LocalPlayerProfile {
        name: name.to_string(),
        skin: "skins/yellow".to_string(),
        face: "faces/regular_eyes".to_string(),
        hat: "hats/soldier_helmet".to_string(),
    }
}

fn new_backend(name: &str) -> Rc<RefCell<GraphwarBackend>> {
    let cfg = Rc::new(RefCell::new(GraphwarPlayerConfig::from(test_profile(name))));
    Rc::new(RefCell::new(GraphwarBackend::new(cfg)))
}

fn start_server(config: ServerThreadConfig) -> GraphwarGameServer {
    let mut server = GraphwarGameServer::new(None, false);
    server.start_with_config(config);
    server
}

fn ipv4_endpoint(server: &mut GraphwarGameServer) -> SocketAddr {
    (Ipv4Addr::LOCALHOST, server.get_server_port().unwrap()).into()
}

fn pump_until(
    clients: &mut [&mut LiveGameClient],
    timeout_ms: u64,
    mut pred: impl FnMut(&[&mut LiveGameClient]) -> bool,
) -> bool {
    let deadline = Instant::now() + Duration::from_millis(timeout_ms);
    while Instant::now() < deadline {
        for c in clients.iter_mut() {
            let _ = c.process();
        }
        if pred(clients) {
            return true;
        }
        std::thread::sleep(Duration::from_millis(2));
    }
    pred(clients)
}

#[derive(Default)]
struct MockCampaignFile {
    content: Option<String>,
    writes: Vec<String>,
    open_mode: Option<CampaignFileMode>,
}

impl MockCampaignFile {
    fn with_existing(text: &str) -> Self {
        Self {
            content: Some(text.to_string()),
            writes: Vec::new(),
            open_mode: None,
        }
    }
}

impl CampaignFileAccess for MockCampaignFile {
    fn open(&mut self, path: &str, mode: CampaignFileMode) -> bool {
        assert_eq!(path, CAMPAIGN_SAVE_PATH);
        match mode {
            CampaignFileMode::Read => {
                if self.content.is_some() {
                    self.open_mode = Some(mode);
                    true
                } else {
                    false
                }
            }
            CampaignFileMode::Write => {
                self.open_mode = Some(mode);
                true
            }
        }
    }

    fn get_as_text(&mut self) -> String {
        assert_eq!(self.open_mode, Some(CampaignFileMode::Read));
        self.content.clone().unwrap_or_default()
    }

    fn store_string(&mut self, text: &str) {
        assert_eq!(self.open_mode, Some(CampaignFileMode::Write));
        self.content = Some(text.to_string());
        self.writes.push(text.to_string());
    }

    fn close(&mut self) {
        self.open_mode = None;
    }
}

#[derive(Default)]
struct MockCampaignNodes {
    visible: BTreeMap<String, bool>,
}

impl CampaignLevelNodes for MockCampaignNodes {
    fn set_level_visible(&mut self, node_name: &str, visible: bool) -> Option<()> {
        self.visible.insert(node_name.to_string(), visible);
        Some(())
    }
}

struct LifecycleHost {
    backend: Rc<RefCell<GraphwarBackend>>,
    live_client: Option<LiveGameClient>,
    campaign: RefCell<GraphwarCampaignControl<MockCampaignNodes>>,
    save_file: MockCampaignFile,
    check_save_calls: usize,
    endgame_updates: usize,
    screens: Vec<Screen>,
    popups: Vec<Screen>,
}

impl LifecycleHost {
    fn new(backend: Rc<RefCell<GraphwarBackend>>, save_file: MockCampaignFile) -> Self {
        Self {
            backend,
            live_client: None,
            campaign: RefCell::new(GraphwarCampaignControl::new(MockCampaignNodes::default())),
            save_file,
            check_save_calls: 0,
            endgame_updates: 0,
            screens: Vec::new(),
            popups: Vec::new(),
        }
    }

    fn stop_client_slot(&mut self) {
        if let Some(client) = self.live_client.take() {
            client.cancel_pending();
        }
        self.backend.borrow_mut().stop_client();
    }
}

impl GameStateTransitionHost for LifecycleHost {
    fn on_show_screen(&mut self, screen: Screen) {
        self.screens.push(screen);
    }

    fn on_show_pop_up(&mut self, popup: Screen) {
        self.popups.push(popup);
    }

    fn on_update_end_game_pop_up(&mut self) {
        self.endgame_updates += 1;
    }

    fn on_check_save_level(&mut self, state: &RootControlState) {
        self.check_save_calls += 1;
        GraphwarRootNode::check_save_level(
            state,
            &self.backend,
            Some(&self.campaign),
            &mut self.save_file,
        );
    }

    fn on_stop_client(&mut self) {
        self.stop_client_slot();
    }

    fn on_stop_server(&mut self) {
        self.backend.borrow_mut().stop_server();
    }
}

impl CommandBusHost for LifecycleHost {
    fn on_show_screen(&mut self, screen: Screen) {
        self.screens.push(screen);
    }

    fn on_show_pop_up(&mut self, popup: Screen) {
        self.popups.push(popup);
    }

    fn on_check_save_level(&mut self, state: &RootControlState) {
        self.check_save_calls += 1;
        GraphwarRootNode::check_save_level(
            state,
            &self.backend,
            Some(&self.campaign),
            &mut self.save_file,
        );
    }

    fn on_stop_client(&mut self) {
        self.stop_client_slot();
    }

    fn on_stop_server(&mut self) {
        self.backend.borrow_mut().stop_server();
    }
}

/// Starts a local campaign `level_0` session on `host`, aims directly at the target,
/// and pumps until `EndingGame` (`winner == Team1`).
fn run_campaign_level0_to_ending_game(
    host: &mut LifecycleHost,
    state: &mut RootControlState,
    seed: u64,
) {
    state.app_mode = AppMode::Campaign;
    state.selected_level = Some("level_0".to_string());
    state.previous_game_state = None;

    let cfg = ServerThreadConfig {
        room_name: "Level 0".to_string(),
        seed: Some(make_seed(seed)),
        virtual_clock: false,
        max_sleep_ms: 0,
        ..ServerThreadConfig::default()
    };
    host.backend.borrow_mut().start_server_with_config(None, cfg);
    let mut client = LiveGameClient::connect_with_backend(
        host.backend.clone(),
        LiveClientMode::Campaign {
            level_key: "level_0".to_string(),
        },
        None,
        true,
        Some(0),
    )
    .expect("local campaign client connects to embedded server");

    assert!(client.wait_for_players());
    assert!(!client.is_replay());
    let conn_id = client
        .local_connection_id()
        .expect("connected campaign client reports live connection_id");
    assert_eq!(
        client
            .module::<GraphwarClientConnectionHandler<TcpStream>>()
            .borrow()
            .connection_id,
        Some(conn_id)
    );
    assert!(host
        .backend
        .borrow()
        .server
        .as_ref()
        .expect("embedded server active")
        .setup_level("level_0"));

    assert!(
        pump_until(&mut [&mut client], 3000, |cs| {
            cs[0].game_state() == GameState::WaitingForFunctions
                && cs[0].entities_snapshot().len() >= 2
                && cs[0].active_local_human_turn().is_some()
        }),
        "campaign level_0 should reach WaitingForFunctions"
    );

    process_game_state_transition(state, host, Some(GraphwarGameState::WaitingForFunctions));
    assert!(
        host.save_file.writes.is_empty(),
        "entering WaitingForFunctions must not save campaign progress"
    );

    let ents = client.entities_snapshot();
    let shooter = ents
        .iter()
        .find(|e| !e.is_target && e.alive)
        .expect("alive campaign soldier");
    let target = ents
        .iter()
        .find(|e| e.is_target && e.alive)
        .expect("alive campaign target");
    let slope = (target.pos_y - shooter.pos_y) / (target.pos_x - shooter.pos_x);
    assert!(client.send_function_fire(&format!("{slope:.6}*x")));

    assert!(
        pump_until(&mut [&mut client], 10_000, |cs| {
            cs[0].game_state() == GameState::EndingGame
        }),
        "direct hit must finish level_0 in EndingGame (state={:?})",
        client.game_state()
    );
    assert_eq!(client.winner_byte(), 0, "Team1 victory expected");
    host.live_client = Some(client);

    process_game_state_transition(state, host, Some(GraphwarGameState::EndingGame));
    assert_eq!(state.previous_game_state, Some(GraphwarGameState::EndingGame));
    assert!(
        host.popups.contains(&Screen::EndGamePopUp),
        "EndingGame must open EndGamePopUp"
    );
}

#[test]
fn campaign_lifecycle_and_no_duplicate_save() {
    #[cfg(not(feature = "player-build"))]
    let baseline = live_client_diag_entry_count();

    // Path A: Auto-return `EndingGame -> Setup` saves `"level_0"` exactly once,
    // and repeated transitions or trailing `exit_play` perform 0 extra writes.
    {
        let backend = new_backend("CampaignAuto");
        let mut host = LifecycleHost::new(backend, MockCampaignFile::default());
        let mut state = RootControlState::new();

        run_campaign_level0_to_ending_game(&mut host, &mut state, 0x1100_0001);
        assert!(
            host.save_file.writes.is_empty() && host.save_file.content.is_none(),
            "entering EndingGame must NOT prematurely save campaign progress"
        );
        assert_eq!(host.check_save_calls, 0);

        process_game_state_transition(&mut state, &mut host, Some(GraphwarGameState::Setup));
        assert_eq!(host.check_save_calls, 1);
        assert_eq!(host.save_file.writes, vec!["level_0"]);
        assert_eq!(host.save_file.content.as_deref(), Some("level_0"));
        assert!(host.live_client.is_none(), "client dropped on campaign completion");
        assert!(host.backend.borrow().client.is_none());
        assert!(host.backend.borrow().server.is_none());
        assert_eq!(host.screens.last(), Some(&Screen::Campaign));
        assert_eq!(host.campaign.borrow().root_node.visible.get("level_0"), Some(&true));
        assert_eq!(host.campaign.borrow().root_node.visible.get("level_1"), Some(&true));
        assert_eq!(host.campaign.borrow().root_node.visible.get("level_2"), Some(&false));

        // Repeated transition or trailing ExitPlay must never write a duplicate save.
        process_game_state_transition(&mut state, &mut host, Some(GraphwarGameState::Setup));
        assert_eq!(
            process_button_pressed(&mut state, &mut host, "exit_play"),
            ButtonCommand::ExitPlay
        );
        assert_eq!(
            host.save_file.writes,
            vec!["level_0"],
            "campaign save must remain written exactly once"
        );
    }

    // Path B: Manual `exit_play` while on `EndingGame` saves `"level_0"` once and clears session.
    {
        let backend = new_backend("CampaignExit");
        let mut host = LifecycleHost::new(backend, MockCampaignFile::default());
        let mut state = RootControlState::new();

        run_campaign_level0_to_ending_game(&mut host, &mut state, 0x1100_0002);
        assert!(host.save_file.writes.is_empty());

        assert_eq!(
            process_button_pressed(&mut state, &mut host, "exit_play"),
            ButtonCommand::ExitPlay
        );
        assert_eq!(host.check_save_calls, 1);
        assert_eq!(host.save_file.writes, vec!["level_0"]);
        assert!(state.selected_level.is_none());
        assert!(host.live_client.is_none());
        assert!(host.backend.borrow().client.is_none());
        assert!(host.backend.borrow().server.is_none());

        // Second `exit_play` is a no-op for disk writes.
        process_button_pressed(&mut state, &mut host, "exit_play");
        assert_eq!(host.save_file.writes, vec!["level_0"]);
    }

    // Path C: Re-clearing `"level_0"` when `"level_3"` is already saved performs 0 writes.
    {
        let backend = new_backend("CampaignMonotonic");
        let mut host = LifecycleHost::new(backend, MockCampaignFile::with_existing("level_3"));
        let mut state = RootControlState::new();

        run_campaign_level0_to_ending_game(&mut host, &mut state, 0x1100_0003);
        process_game_state_transition(&mut state, &mut host, Some(GraphwarGameState::Setup));
        assert_eq!(host.check_save_calls, 1);
        assert!(
            host.save_file.writes.is_empty(),
            "monotonic save guard must perform 0 writes when level_3 is already saved"
        );
        assert_eq!(host.save_file.content.as_deref(), Some("level_3"));
    }

    #[cfg(not(feature = "player-build"))]
    assert_eq!(
        live_client_diag_entry_count(),
        baseline,
        "all campaign LiveGameClient sidecar entries must be cleaned on Drop"
    );
}

#[test]
fn create_join_and_no_cross_room_queue_leakage() {
    #[cfg(not(feature = "player-build"))]
    let baseline = live_client_diag_entry_count();

    // ---- Room A ----
    let mut server_a = start_server(ServerThreadConfig {
        bind_addr: "127.0.0.1:0".to_string(),
        room_name: "Room Alpha".to_string(),
        seed: Some(make_seed(0xAA00_0001)),
        max_sleep_ms: 0,
        ..ServerThreadConfig::default()
    });
    let addr_a = ipv4_endpoint(&mut server_a);

    let mut host_a = LiveGameClient::connect_network(
        LiveClientMode::MultiplayerHost,
        addr_a,
        test_profile("AlphaHost"),
        true,
        None,
    );
    assert!(pump_until(&mut [&mut host_a], 3000, |cs| {
        cs[0].game_state() == GameState::Setup && !cs[0].local_player_ids().is_empty()
    }));

    let peer_a_backend = new_backend("AlphaPeer");
    let peer_a_chats: Rc<RefCell<Vec<String>>> = Rc::new(RefCell::new(Vec::new()));
    {
        let chats = peer_a_chats.clone();
        peer_a_backend
            .borrow_mut()
            .subscribe_to_event("chat_message_event", move |ev| {
                if let GraphwarEvent::ChatMessage(ge::ChatMessageEvent { message, .. }) = ev {
                    chats.borrow_mut().push(message.clone());
                }
            });
    }
    let mut peer_a = LiveGameClient::connect_with_backend(
        peer_a_backend.clone(),
        LiveClientMode::MultiplayerJoin,
        Some(addr_a),
        true,
        None,
    )
    .expect("peer_a connects to Room A");
    assert!(pump_until(&mut [&mut host_a, &mut peer_a], 3000, |cs| {
        cs.iter()
            .all(|c| c.players_snapshot().len() == 2 && !c.local_player_ids().is_empty())
    }));

    let host_a_conn = host_a.local_connection_id().expect("host_a connection_id");
    let peer_a_conn = peer_a.local_connection_id().expect("peer_a connection_id");
    assert_ne!(host_a_conn, peer_a_conn);
    assert_eq!(
        host_a
            .module::<GraphwarClientConnectionHandler<TcpStream>>()
            .borrow()
            .connection_id,
        Some(host_a_conn)
    );
    assert_eq!(
        peer_a
            .module::<GraphwarClientConnectionHandler<TcpStream>>()
            .borrow()
            .connection_id,
        Some(peer_a_conn)
    );

    #[cfg(not(feature = "player-build"))]
    assert_eq!(live_client_diag_entry_count(), baseline + 2);

    assert!(host_a.send_chat("alpha-only-chat"));
    assert!(pump_until(&mut [&mut host_a, &mut peer_a], 3000, |_| {
        peer_a_chats.borrow().iter().any(|msg| msg == "alpha-only-chat")
    }));
    #[cfg(not(feature = "player-build"))]
    assert!(
        peer_a
            .pending_chat_messages()
            .iter()
            .any(|(_, msg)| msg == "alpha-only-chat"),
        "dev sidecar must observe Room A chat message"
    );

    assert!(host_a.send_start_game());
    assert!(pump_until(&mut [&mut host_a, &mut peer_a], 4000, |cs| {
        cs.iter().all(|c| {
            c.game_state() == GameState::WaitingForFunctions && c.entities_snapshot().len() >= 2
        })
    }));

    let fired_a = if host_a.active_local_human_turn().is_some() {
        host_a.send_function_fire("0")
    } else {
        peer_a.send_function_fire("0")
    };
    assert!(fired_a);
    assert!(pump_until(&mut [&mut host_a, &mut peer_a], 4000, |cs| {
        cs.iter()
            .all(|c| !c.module::<FunctionHistoryRecorder>().borrow().entries().is_empty())
    }));

    #[cfg(not(feature = "player-build"))]
    let room_a_obstacles = host_a.current_obstacles();
    #[cfg(not(feature = "player-build"))]
    {
        assert!(!room_a_obstacles.is_empty(), "Room A must populate current_obstacles");
        assert_eq!(host_a.last_fired_expression(), "0");
        assert!(host_a.frames_received() > 0 && host_a.frames_sent() > 0);
        assert!(host_a.ticks_processed() > 0);
    }

    // Leave Room A completely and drop both clients -> sidecar entries must drop to baseline.
    peer_a.disconnect();
    peer_a_backend.borrow_mut().stop_client();
    host_a.disconnect();
    drop(peer_a);
    drop(host_a);
    server_a.stop();

    #[cfg(not(feature = "player-build"))]
    assert_eq!(
        live_client_diag_entry_count(),
        baseline,
        "dropping Room A clients must remove both sidecar entries"
    );

    // ---- Room B ----
    let mut server_b = start_server(ServerThreadConfig {
        bind_addr: "127.0.0.1:0".to_string(),
        room_name: "Room Beta".to_string(),
        seed: Some(make_seed(0xBB00_0002)),
        max_sleep_ms: 0,
        ..ServerThreadConfig::default()
    });
    let addr_b = ipv4_endpoint(&mut server_b);

    let mut host_b = LiveGameClient::connect_network(
        LiveClientMode::MultiplayerHost,
        addr_b,
        test_profile("BetaHost"),
        true,
        None,
    );
    assert!(pump_until(&mut [&mut host_b], 3000, |cs| {
        cs[0].game_state() == GameState::Setup && !cs[0].local_player_ids().is_empty()
    }));
    let mut peer_b = LiveGameClient::connect_network(
        LiveClientMode::MultiplayerJoin,
        addr_b,
        test_profile("BetaPeer"),
        true,
        None,
    );
    assert!(pump_until(&mut [&mut host_b, &mut peer_b], 3000, |cs| {
        cs.iter().all(|c| {
            c.players_snapshot().len() == 2
                && c.player_names_map().len() == 2
                && !c.local_player_ids().is_empty()
        })
    }));

    #[cfg(not(feature = "player-build"))]
    assert_eq!(live_client_diag_entry_count(), baseline + 2);

    for client in [&host_b, &peer_b] {
        assert_eq!(client.room_name(), "Room Beta");
        let names: Vec<String> = client
            .players_snapshot()
            .into_iter()
            .filter_map(|p| p.name)
            .collect();
        assert!(names.iter().any(|n| n == "BetaHost"));
        assert!(names.iter().any(|n| n == "BetaPeer"));
        assert!(
            names.iter().all(|n| !n.starts_with("Alpha")),
            "Room A players must never leak into Room B: {names:?}"
        );
        assert!(
            client.module::<FunctionHistoryRecorder>().borrow().entries().is_empty(),
            "Room A shot history must never leak into Room B"
        );
        #[cfg(not(feature = "player-build"))]
        {
            assert!(
                client
                    .pending_chat_messages()
                    .iter()
                    .all(|(_, msg)| msg != "alpha-only-chat"),
                "Room A chat must never leak into Room B"
            );
            assert!(
                client.pending_effect_spawns().is_empty(),
                "Room A pending effects must never leak into Room B"
            );
            assert!(
                client.dead_since_tick().is_empty(),
                "Room A death ticks must never leak into Room B"
            );
            assert!(client.current_obstacles().is_empty());
            assert!(client.last_fired_expression().is_empty());
            assert!(client.last_corrected_function().is_empty());
            assert!(client.last_fired_soldier().is_none());
            assert!(client.last_function_points().is_none());
            assert!(client.effect_spawn_counts().is_empty());
            assert!(client.last_effect_pos().is_none());
        }
    }

    assert!(host_b.send_start_game());
    assert!(pump_until(&mut [&mut host_b, &mut peer_b], 4000, |cs| {
        cs.iter().all(|c| {
            c.game_state() == GameState::WaitingForFunctions && c.entities_snapshot().len() >= 2
        })
    }));
    #[cfg(not(feature = "player-build"))]
    {
        let room_b_obstacles = host_b.current_obstacles();
        assert!(!room_b_obstacles.is_empty());
        assert_ne!(
            room_b_obstacles, room_a_obstacles,
            "Room B obstacles must reflect Room B seed, not Room A"
        );
    }

    peer_b.disconnect();
    host_b.disconnect();
    drop(peer_b);
    drop(host_b);
    server_b.stop();

    #[cfg(not(feature = "player-build"))]
    assert_eq!(
        live_client_diag_entry_count(),
        baseline,
        "dropping Room B clients must return sidecar entry count to baseline"
    );
}

#[test]
fn reconnect_rejoin_resubscribe_clean() {
    #[cfg(not(feature = "player-build"))]
    let baseline = live_client_diag_entry_count();

    let mut server = start_server(ServerThreadConfig {
        bind_addr: "127.0.0.1:0".to_string(),
        room_name: "Rejoin Room".to_string(),
        seed: Some(make_seed(0xCC00_0003)),
        max_sleep_ms: 0,
        ..ServerThreadConfig::default()
    });
    let addr = ipv4_endpoint(&mut server);

    let mut host = LiveGameClient::connect_network(
        LiveClientMode::MultiplayerHost,
        addr,
        test_profile("HostStay"),
        true,
        None,
    );
    assert!(pump_until(&mut [&mut host], 3000, |cs| {
        cs[0].game_state() == GameState::Setup && !cs[0].local_player_ids().is_empty()
    }));

    // Persistent backend simulating `GraphwarRootNode`'s long-lived UI subscriptions across joins.
    let peer_backend = new_backend("RejoinPeer");
    let chat_log: Rc<RefCell<Vec<String>>> = Rc::new(RefCell::new(Vec::new()));
    let lock_log: Rc<RefCell<Vec<bool>>> = Rc::new(RefCell::new(Vec::new()));
    {
        let chats = chat_log.clone();
        peer_backend
            .borrow_mut()
            .subscribe_to_event("chat_message_event", move |ev| {
                if let GraphwarEvent::ChatMessage(ge::ChatMessageEvent { message, .. }) = ev {
                    chats.borrow_mut().push(message.clone());
                }
            });
        let locks = lock_log.clone();
        peer_backend
            .borrow_mut()
            .subscribe_to_event("lock_info_event", move |ev| {
                if let GraphwarEvent::LockInfo(ge::LockInfoEvent { lock }) = ev {
                    locks.borrow_mut().push(*lock);
                }
            });
    }

    // ---- Connection 1 ----
    let mut peer1 = LiveGameClient::connect_with_backend(
        peer_backend.clone(),
        LiveClientMode::MultiplayerJoin,
        Some(addr),
        true,
        None,
    )
    .expect("peer connection 1 installs client");
    assert!(pump_until(&mut [&mut host, &mut peer1], 3000, |cs| {
        cs.iter()
            .all(|c| c.players_snapshot().len() == 2 && !c.local_player_ids().is_empty())
    }));

    let host_conn_id = host.local_connection_id().expect("host has live connection_id");
    let peer1_conn_id = peer1
        .local_connection_id()
        .expect("peer1 has live connection_id");
    assert_ne!(peer1_conn_id, host_conn_id);
    assert_eq!(
        peer1
            .module::<GraphwarClientConnectionHandler<TcpStream>>()
            .borrow()
            .connection_id,
        Some(peer1_conn_id)
    );

    let old_gsm = Rc::downgrade(&peer1.module::<GraphwarGameStateManager>());
    let old_local = Rc::downgrade(&peer1.module::<GraphwarLocalPlayerManager>());
    let old_history = Rc::downgrade(&peer1.module::<FunctionHistoryRecorder>());
    let old_conn = Rc::downgrade(&peer1.module::<GraphwarClientConnectionHandler<TcpStream>>());

    lock_log.borrow_mut().clear();
    assert!(host.send_chat("conn1-ping"));
    assert!(host.send_lock(true));
    assert!(pump_until(&mut [&mut host, &mut peer1], 3000, |cs| {
        cs[1].is_locked() && chat_log.borrow().iter().any(|m| m == "conn1-ping")
    }));
    assert_eq!(
        chat_log.borrow().iter().filter(|m| m.as_str() == "conn1-ping").count(),
        1,
        "connection 1 persistent chat callback must fire exactly once"
    );
    assert_eq!(
        lock_log.borrow().iter().filter(|&&l| l).count(),
        1,
        "connection 1 persistent lock callback must fire exactly once"
    );

    // Explicit disconnect + stop_client must drop GraphwarClientConnectionHandler immediately
    // (Wave L2 removed the redundant strong `conn_handler` Rc on LiveGameClient) and leave
    // `local_connection_id()` safely returning `None`.
    peer1.disconnect();
    peer_backend.borrow_mut().stop_client();
    assert!(
        old_conn.upgrade().is_none(),
        "ClientConnectionHandler must drop on stop_client without LiveGameClient pinning it"
    );
    assert_eq!(
        peer1.local_connection_id(),
        None,
        "local_connection_id() must return None cleanly after stop_client"
    );
    drop(peer1);
    assert!(pump_until(&mut [&mut host], 3000, |cs| {
        cs[0].players_snapshot().len() == 1
    }));
    assert!(old_gsm.upgrade().is_none(), "old GameStateManager must drop on disconnect");
    assert!(old_local.upgrade().is_none(), "old LocalPlayerManager must drop on disconnect");
    assert!(old_history.upgrade().is_none(), "old FunctionHistoryRecorder must drop on disconnect");
    assert!(old_conn.upgrade().is_none(), "old ClientConnectionHandler must drop on disconnect");

    #[cfg(not(feature = "player-build"))]
    assert_eq!(live_client_diag_entry_count(), baseline + 1);

    // ---- Connection 2 (reconnect to same server on SAME persistent backend) ----
    assert!(host.send_lock(false));
    assert!(pump_until(&mut [&mut host], 3000, |cs| !cs[0].is_locked()));
    chat_log.borrow_mut().clear();
    lock_log.borrow_mut().clear();

    let mut peer2 = LiveGameClient::connect_with_backend(
        peer_backend.clone(),
        LiveClientMode::MultiplayerJoin,
        Some(addr),
        true,
        None,
    )
    .expect("peer connection 2 installs client");
    assert!(pump_until(&mut [&mut host, &mut peer2], 3000, |cs| {
        cs.iter()
            .all(|c| c.players_snapshot().len() == 2 && !c.local_player_ids().is_empty())
    }));
    let peer2_conn_id = peer2
        .local_connection_id()
        .expect("reconnected peer2 must query live connection_id");
    assert_ne!(peer2_conn_id, host_conn_id);
    assert_ne!(
        peer2_conn_id, peer1_conn_id,
        "reconnecting peer must receive a fresh server-assigned connection_id"
    );
    assert_eq!(
        peer2
            .module::<GraphwarClientConnectionHandler<TcpStream>>()
            .borrow()
            .connection_id,
        Some(peer2_conn_id)
    );

    lock_log.borrow_mut().clear();
    assert!(host.send_chat("conn2-alpha"));
    assert!(host.send_lock(true));
    assert!(host.send_chat("conn2-beta"));
    assert!(pump_until(&mut [&mut host, &mut peer2], 3000, |cs| {
        cs[1].is_locked() && chat_log.borrow().iter().any(|m| m == "conn2-beta")
    }));
    assert_eq!(
        chat_log.borrow().iter().filter(|m| m.as_str() == "conn2-alpha").count(),
        1,
        "reconnected chat callback must fire once for conn2-alpha (0 missed, 0 duplicated)"
    );
    assert_eq!(
        chat_log.borrow().iter().filter(|m| m.as_str() == "conn2-beta").count(),
        1,
        "reconnected chat callback must fire once for conn2-beta (0 missed, 0 duplicated)"
    );
    assert_eq!(
        lock_log.borrow().iter().filter(|&&l| l).count(),
        1,
        "reconnected lock callback must fire once (0 missed, 0 duplicated)"
    );

    // ---- Connection 3 (direct replacement without stop_client, matching the remote join button) ----
    assert!(host.send_lock(false));
    assert!(pump_until(&mut [&mut host, &mut peer2], 3000, |cs| {
        cs.iter().all(|c| !c.is_locked())
    }));
    let old2_gsm = Rc::downgrade(&peer2.module::<GraphwarGameStateManager>());
    let old2_local = Rc::downgrade(&peer2.module::<GraphwarLocalPlayerManager>());
    chat_log.borrow_mut().clear();

    let peer2_replaced = LiveGameClient::connect_with_backend(
        peer_backend.clone(),
        LiveClientMode::MultiplayerJoin,
        Some(addr),
        true,
        None,
    )
    .expect("peer connection 3 replaces client in-place");
    // Drop the old wrapper directly, matching `self.live_client = Some(new_client)` in Root.
    drop(peer2);
    let mut peer3 = peer2_replaced;

    assert!(old2_gsm.upgrade().is_none(), "replaced GameStateManager must drop cleanly");
    assert!(old2_local.upgrade().is_none(), "replaced LocalPlayerManager must drop cleanly");
    assert!(pump_until(&mut [&mut host, &mut peer3], 3000, |cs| {
        !cs[1].local_player_ids().is_empty() && cs[1].game_state() == GameState::Setup
    }));
    let peer3_conn_id = peer3
        .local_connection_id()
        .expect("in-place replaced peer3 must query live connection_id");
    assert_ne!(peer3_conn_id, host_conn_id);
    assert_ne!(peer3_conn_id, peer2_conn_id);
    assert_eq!(
        peer3
            .module::<GraphwarClientConnectionHandler<TcpStream>>()
            .borrow()
            .connection_id,
        Some(peer3_conn_id)
    );

    assert!(host.send_chat("conn3-gamma"));
    assert!(pump_until(&mut [&mut host, &mut peer3], 3000, |_| {
        chat_log.borrow().iter().any(|m| m == "conn3-gamma")
    }));
    assert_eq!(
        chat_log.borrow().iter().filter(|m| m.as_str() == "conn3-gamma").count(),
        1,
        "in-place replaced client must still fire persistent callbacks exactly once"
    );

    peer3.disconnect();
    peer_backend.borrow_mut().stop_client();
    drop(peer3);
    host.disconnect();
    drop(host);
    server.stop();

    #[cfg(not(feature = "player-build"))]
    assert_eq!(
        live_client_diag_entry_count(),
        baseline,
        "all reconnect clients must clean up sidecar entries on Drop"
    );
}

#[test]
fn leave_cleanup_releases_managers_and_bots() {
    #[cfg(not(feature = "player-build"))]
    let baseline = live_client_diag_entry_count();

    let backend = new_backend("BotLeaveHost");
    backend.borrow_mut().start_server_with_config(
        None,
        ServerThreadConfig {
            room_name: "Bot Cleanup".to_string(),
            seed: Some(make_seed(0xDD00_0004)),
            max_sleep_ms: 0,
            ..ServerThreadConfig::default()
        },
    );
    let mut host = LiveGameClient::connect_with_backend(
        backend.clone(),
        LiveClientMode::MultiplayerHost,
        None,
        true,
        None,
    )
    .expect("host connects to local server");
    assert!(pump_until(&mut [&mut host], 3000, |cs| {
        cs[0].game_state() == GameState::Setup && !cs[0].local_player_ids().is_empty()
    }));

    // Simultaneous turns + high-strength bot ensures a worker thread is actively thinking on match start.
    assert!(host.send_turn_mode_change());
    assert!(host.send_add_bot(1000));
    let bots = host.module::<ComputerPlayers>();
    assert!(pump_until(&mut [&mut host], 4000, |cs| {
        cs[0].turn_mode() == TurnMode::SimultaneousTurns && bots.borrow().len() == 1
    }));

    assert!(host.send_start_game());
    assert!(pump_until(&mut [&mut host], 4000, |cs| {
        cs[0].game_state() == GameState::WaitingForFunctions
            && bots.borrow().iter().any(|(_, b)| !b.can_think())
    }), "bot worker should enter active thinking state during WaitingForFunctions");

    let wk_gsm = Rc::downgrade(&host.module::<GraphwarGameStateManager>());
    let wk_local = Rc::downgrade(&host.module::<GraphwarLocalPlayerManager>());
    let wk_conn = Rc::downgrade(&host.module::<GraphwarClientConnectionHandler<TcpStream>>());
    let wk_hist = Rc::downgrade(&host.module::<FunctionHistoryRecorder>());
    let wk_obs = Rc::downgrade(&host.module::<GraphwarObstacleManager>());
    let wk_bots = Rc::downgrade(&bots);
    let wk_modules = host.remote_host.modules().clone();

    // Teardown sequence matching `GraphwarRootNode::stop_live_session()`.
    host.cancel_pending();
    assert!(
        bots.borrow().iter().all(|(_, b)| b.can_think()),
        "cancel_pending must detach all active bot worker threads immediately"
    );
    drop(bots);

    backend.borrow_mut().stop_client();
    drop(host);
    backend.borrow_mut().stop_server();

    assert!(wk_gsm.upgrade().is_none(), "GraphwarGameStateManager leaked after leave");
    assert!(wk_local.upgrade().is_none(), "GraphwarLocalPlayerManager leaked after leave");
    assert!(wk_conn.upgrade().is_none(), "GraphwarClientConnectionHandler leaked after leave");
    assert!(wk_hist.upgrade().is_none(), "FunctionHistoryRecorder leaked after leave");
    assert!(wk_obs.upgrade().is_none(), "GraphwarObstacleManager leaked after leave");
    assert!(wk_bots.upgrade().is_none(), "ComputerPlayers leaked after leave");
    assert!(wk_modules.upgrade().is_none(), "GraphwarModuleContainer leaked after leave");
    assert!(backend.borrow().client.is_none());
    assert!(backend.borrow().server.is_none());

    #[cfg(not(feature = "player-build"))]
    assert_eq!(
        live_client_diag_entry_count(),
        baseline,
        "leaving session with active bot must leave 0 leaked sidecar entries"
    );
}

fn build_synthetic_campaign_victory_replay() -> Vec<EventInfo> {
    let ev = |tick: u32, event: GraphwarEvent| EventInfo { event, tick };
    vec![
        ev(0, GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 1 })),
        ev(0, GraphwarEvent::GameNameInfo(ge::GameNameInfoEvent { game_name: "Replay Match".into() })),
        ev(0, GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state: GraphwarGameState::Setup })),
        ev(10, GraphwarEvent::ClearObstacles(ge::ClearObstaclesEvent {})),
        ev(10, GraphwarEvent::AddObstacle(ge::AddObstacleEvent { pos_x: 4.0, pos_y: 2.0, radius: 3.0 })),
        ev(10, GraphwarEvent::AddObstacle(ge::AddObstacleEvent { pos_x: -6.0, pos_y: -3.0, radius: 2.5 })),
        ev(10, GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent { player_id: 10, connection_id: 2 })),
        ev(10, GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent { soldier_id: 11, player_id: 10 })),
        ev(10, GraphwarEvent::TeamInfo(ge::TeamInfoEvent { entity_id: 11, team: GraphwarTeam::Team1 })),
        ev(10, GraphwarEvent::LifeInfo(ge::LifeInfoEvent { entity_id: 11, alive: true })),
        ev(10, GraphwarEvent::PosInfo(ge::PosInfoEvent { entity_id: 11, pos_x: -10.0, pos_y: 0.0, radius: 1.0 })),
        ev(10, GraphwarEvent::TeamInfo(ge::TeamInfoEvent { entity_id: 12, team: GraphwarTeam::Team2 })),
        ev(10, GraphwarEvent::LifeInfo(ge::LifeInfoEvent { entity_id: 12, alive: true })),
        ev(10, GraphwarEvent::PosInfo(ge::PosInfoEvent { entity_id: 12, pos_x: 10.0, pos_y: 0.0, radius: 1.0 })),
        ev(10, GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state: GraphwarGameState::WaitingForFunctions })),
        // First standard checkpoint at tick 12 so initial load stops after obstacles and before the tick-20 shot.
        ev(12, GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state: GraphwarGameState::ExecutingResults })),
        ev(20, GraphwarEvent::FunctionFire(ge::FunctionFireEvent { soldier_id: 11 })),
        ev(20, GraphwarEvent::FunctionInfo(ge::FunctionInfoEvent {
            owner_id: 11,
            function: "0.5*x".to_string(),
            corrected_function: Some("0.5*x + 5.0".to_string()),
        })),
        ev(20, GraphwarEvent::FunctionPoints(ge::FunctionPointsEvent {
            owner_id: 11,
            start_x: -10.0,
            start_y: 0.0,
            end_x: 10.0,
        })),
        ev(20, GraphwarEvent::EffectInfo(ge::EffectInfoEvent {
            effect_id: 100,
            pos_x: 10.0,
            pos_y: 0.0,
            effect_type: EffectType::Explosion,
            start_tick: 20,
        })),
        ev(20, GraphwarEvent::ChatMessage(ge::ChatMessageEvent {
            entity_id: 10,
            message: "replay-shot-chat".to_string(),
        })),
        ev(30, GraphwarEvent::LifeInfo(ge::LifeInfoEvent { entity_id: 12, alive: false })),
        ev(30, GraphwarEvent::EffectInfo(ge::EffectInfoEvent {
            effect_id: 101,
            pos_x: 10.0,
            pos_y: 0.0,
            effect_type: EffectType::Death,
            start_tick: 30,
        })),
        ev(30, GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state: GraphwarGameState::EndingGame })),
    ]
}

#[test]
fn replay_start_rewind_resubscribe_and_no_campaign_save() {
    #[cfg(not(feature = "player-build"))]
    let baseline = live_client_diag_entry_count();

    let backend = new_backend("ReplayViewer");
    let obs_hits = Rc::new(RefCell::new(0usize));
    let eff_hits = Rc::new(RefCell::new(0usize));
    let fn_hits = Rc::new(RefCell::new(0usize));
    let chat_hits = Rc::new(RefCell::new(0usize));
    let tick_values: Rc<RefCell<Vec<u32>>> = Rc::new(RefCell::new(Vec::new()));
    {
        let obs = obs_hits.clone();
        backend
            .borrow_mut()
            .subscribe_to_event("add_obstacle_event", move |_| *obs.borrow_mut() += 1);
        let eff = eff_hits.clone();
        backend
            .borrow_mut()
            .subscribe_to_event("effect_info_event", move |_| *eff.borrow_mut() += 1);
        let funcs = fn_hits.clone();
        backend
            .borrow_mut()
            .subscribe_to_event("function_info_event", move |_| *funcs.borrow_mut() += 1);
        let chats = chat_hits.clone();
        backend
            .borrow_mut()
            .subscribe_to_event("chat_message_event", move |_| *chats.borrow_mut() += 1);
        let ticks = tick_values.clone();
        backend
            .borrow_mut()
            .subscribe_to_event("tick_event", move |ev| {
                if let GraphwarEvent::Tick(ge::TickEvent { current_tick }) = ev {
                    ticks.borrow_mut().push(*current_tick);
                }
            });
    }

    let events = build_synthetic_campaign_victory_replay();
    let mut client = LiveGameClient::from_replay_with_backend(backend.clone(), events, None);
    assert!(client.is_replay());
    assert!(client.is_paused(), "replay starts paused at first checkpoint");
    // Synthetic replay opens with `NewConnection(1)` at tick 0 -> `ConnectedToServer(1)`.
    assert_eq!(client.local_connection_id(), Some(1));
    assert_eq!(
        client
            .module::<GraphwarClientConnectionHandler<TcpStream>>()
            .borrow()
            .connection_id,
        Some(1)
    );
    // An empty replay without `NewConnection` reports `local_connection_id() == None`.
    let empty_replay = LiveGameClient::from_replay(Vec::new(), None, test_profile("EmptyReplay"));
    assert_eq!(empty_replay.local_connection_id(), None);
    drop(empty_replay);
    // Wave L2: `!self.is_replay()` guards all outbound write helpers in replay mode.
    assert!(!client.send_start_game());
    assert!(!client.send_lock(true));
    assert!(!client.send_chat("blocked-in-replay"));
    assert!(!client.send_function_update("x"));
    assert!(!client.send_function_fire("x"));

    #[cfg(not(feature = "player-build"))]
    let before_key = client.diag_key_id();
    #[cfg(not(feature = "player-build"))]
    assert_eq!(live_client_diag_entry_count(), baseline + 1);

    // Initial checkpoint auto-advances to tick 10 (2 obstacles delivered once each).
    assert_eq!(*obs_hits.borrow(), 2);

    // Seek forward past tick 20 shot/chat/explosion AND tick 30 death/EndingGame.
    client.replay_seek_tick(32);
    assert_eq!(*obs_hits.borrow(), 2);
    assert_eq!(*fn_hits.borrow(), 1);
    assert_eq!(*eff_hits.borrow(), 2);
    assert_eq!(*chat_hits.borrow(), 1);

    #[cfg(not(feature = "player-build"))]
    let (sync_before_rewind, ticks_before_rewind) = {
        assert_eq!(client.last_fired_expression(), "0.5*x");
        assert_eq!(client.last_corrected_function(), "0.5*x + 5.0");
        assert_eq!(client.last_fired_soldier(), Some(11));
        assert_eq!(client.last_function_points(), Some((11, -10.0, 0.0, 10.0)));
        assert_eq!(client.effect_spawn_counts().get("ExplosionEffect"), Some(&1));
        assert_eq!(client.effect_spawn_counts().get("DeathEffect"), Some(&1));
        assert_eq!(client.last_effect_pos(), Some((10.0, 0.0)));
        assert_eq!(client.current_obstacles().len(), 2);
        assert_eq!(client.pending_effect_spawns().len(), 2);
        assert_eq!(
            client.pending_chat_messages(),
            vec![(10, "replay-shot-chat".to_string())]
        );
        // `inject_events` dispatches tick-30 `LifeInfo` while `current_tick` is still at the
        // preceding event tick (20), before advancing `tick_handler_tick` to 30.
        assert_eq!(client.dead_since_tick().get(&12), Some(&20));
        assert_eq!(client.event_count("FunctionInfo"), 1);
        assert!(client.state_sync_progress() >= 3);
        assert!(client.ticks_processed() > 0);
        (client.state_sync_progress(), client.ticks_processed())
    };

    // Capture Weak handles to pre-rewind managers.
    let old_gsm = Rc::downgrade(&client.module::<GraphwarGameStateManager>());
    let old_hist = Rc::downgrade(&client.module::<FunctionHistoryRecorder>());
    let old_obs = Rc::downgrade(&client.module::<GraphwarObstacleManager>());
    let old_local = Rc::downgrade(&client.module::<GraphwarLocalPlayerManager>());

    // Backward seek to tick 5 (< 32) triggers `reset_managers_for_replay_rewind()`.
    // Only tick-0 events (Setup, no obstacles/shots/effects/chats/deaths) are replayed up to tick 5.
    *obs_hits.borrow_mut() = 0;
    *eff_hits.borrow_mut() = 0;
    *fn_hits.borrow_mut() = 0;
    *chat_hits.borrow_mut() = 0;
    tick_values.borrow_mut().clear();

    client.replay_seek_tick(5);

    assert!(old_gsm.upgrade().is_none(), "old GameStateManager must drop on rewind");
    assert!(old_hist.upgrade().is_none(), "old FunctionHistoryRecorder must drop on rewind");
    assert!(old_obs.upgrade().is_none(), "old ObstacleManager must drop on rewind");
    assert!(old_local.upgrade().is_none(), "old LocalPlayerManager must drop on rewind");
    assert_eq!(*obs_hits.borrow(), 0);
    assert_eq!(*fn_hits.borrow(), 0);
    assert_eq!(*eff_hits.borrow(), 0);
    assert_eq!(*chat_hits.borrow(), 0);

    #[cfg(not(feature = "player-build"))]
    {
        assert_eq!(
            client.diag_key_id(),
            before_key,
            "rewind must preserve move-safe sidecar key"
        );
        assert_eq!(live_client_diag_entry_count(), baseline + 1);
        // Exact 10 per-shot/obstacle/effect/chat/death fields cleared by `reset_for_replay_rewind`
        // (Wave L1 fixed the rewind gap by clearing `pending_chat_messages` alongside effects & deaths):
        assert!(client.last_fired_expression().is_empty());
        assert!(client.last_fired_soldier().is_none());
        assert!(client.last_function_points().is_none());
        assert!(client.last_corrected_function().is_empty());
        assert!(client.effect_spawn_counts().is_empty());
        assert!(client.last_effect_pos().is_none());
        assert!(client.current_obstacles().is_empty());
        assert!(client.pending_effect_spawns().is_empty());
        assert!(client.pending_chat_messages().is_empty());
        assert!(client.dead_since_tick().is_empty());
        // Cumulative counters preserved across rewind:
        assert_eq!(client.state_sync_progress(), sync_before_rewind);
        assert_eq!(client.event_count("FunctionInfo"), 1);
        assert!(client.ticks_processed() >= ticks_before_rewind);
        assert_eq!(client.frames_received(), 0);
        assert_eq!(client.frames_sent(), 0);
    }

    // Forward seek again through obstacles (10), shot/chat (20), and death/EndingGame (30).
    tick_values.borrow_mut().clear();
    client.replay_seek_tick(35);

    assert_eq!(
        *obs_hits.borrow(),
        2,
        "resubscribed add_obstacle_event must fire exactly once per obstacle"
    );
    assert_eq!(
        *fn_hits.borrow(),
        1,
        "resubscribed function_info_event must fire exactly once"
    );
    assert_eq!(
        *eff_hits.borrow(),
        2,
        "resubscribed effect_info_event must fire exactly once per effect"
    );
    assert_eq!(
        *chat_hits.borrow(),
        1,
        "resubscribed chat_message_event must fire exactly once"
    );

    // Every tick_event delivered during forward seek must have a strictly increasing tick
    // (0 missed, 0 duplicated from double-subscription).
    {
        let ticks = tick_values.borrow();
        assert!(!ticks.is_empty(), "forward seek must emit tick_event callbacks");
        for pair in ticks.windows(2) {
            assert!(
                pair[1] > pair[0],
                "duplicate or out-of-order tick_event detected after rewind: {ticks:?}"
            );
        }
    }

    #[cfg(not(feature = "player-build"))]
    {
        assert_eq!(client.last_fired_expression(), "0.5*x");
        assert_eq!(client.last_corrected_function(), "0.5*x + 5.0");
        assert_eq!(client.last_fired_soldier(), Some(11));
        assert_eq!(client.last_function_points(), Some((11, -10.0, 0.0, 10.0)));
        assert_eq!(client.effect_spawn_counts().get("ExplosionEffect"), Some(&1));
        assert_eq!(client.effect_spawn_counts().get("DeathEffect"), Some(&1));
        assert_eq!(client.last_effect_pos(), Some((10.0, 0.0)));
        assert_eq!(client.current_obstacles().len(), 2);
        assert_eq!(client.pending_effect_spawns().len(), 2);
        assert_eq!(
            client.pending_chat_messages(),
            vec![(10, "replay-shot-chat".to_string())]
        );
        // `inject_events` dispatches tick-30 `LifeInfo` while `current_tick` is still at the
        // preceding event tick (20), before advancing `tick_handler_tick` to 30.
        assert_eq!(client.dead_since_tick().get(&12), Some(&20));
    }

    // Verify replay ending (even with Team1 victory) performs 0 campaign saves.
    assert_eq!(client.game_state(), GameState::EndingGame);
    assert_eq!(client.winner_byte(), 0, "Team1 won inside replay");

    let mut host = LifecycleHost::new(backend.clone(), MockCampaignFile::default());
    host.live_client = Some(client);
    let mut state = RootControlState::new();
    state.app_mode = AppMode::Replay;
    state.selected_level = None;

    process_game_state_transition(&mut state, &mut host, Some(GraphwarGameState::EndingGame));
    assert!(
        !host.popups.contains(&Screen::EndGamePopUp),
        "EndingGame in AppMode::Replay must keep EndGamePopUp hidden (Linux 2.0.60 0x3a6f50..0x3a6f5e)"
    );
    assert_eq!(
        host.endgame_updates, 0,
        "EndingGame in AppMode::Replay must not call on_update_end_game_pop_up"
    );
    process_game_state_transition(&mut state, &mut host, Some(GraphwarGameState::Setup));
    // Direct check_save_level call also short-circuits cleanly on `selected_level == None`.
    GraphwarRootNode::check_save_level(
        &state,
        &host.backend,
        Some(&host.campaign),
        &mut host.save_file,
    );
    assert_eq!(
        process_button_pressed(&mut state, &mut host, "exit_play"),
        ButtonCommand::ExitPlay
    );
    assert_eq!(host.check_save_calls, 0, "Replay transitions/exit must not invoke on_check_save_level");
    assert!(
        host.save_file.writes.is_empty() && host.save_file.content.is_none(),
        "Replay ending and exit must perform 0 campaign saves"
    );

    drop(host);
    #[cfg(not(feature = "player-build"))]
    assert_eq!(
        live_client_diag_entry_count(),
        baseline,
        "dropping replay client must clean up its sidecar entry"
    );
}

#[test]
fn direct_backend_session_lifecycle_without_live_client_wrapper() {
    use gw2_rebuild::graphwar_backend::BackendProcessHost;
    use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
    use gw2_rebuild::graphwar_life_manager::GraphwarLifeManager;
    use gw2_rebuild::graphwar_plane_pos_manager::GraphwarPlanePosManager;
    use gw2_rebuild::graphwar_replay_player::{GraphwarReplayPlayer, ReplayInjectTarget};
    use gw2_rebuild::graphwar_soldier_manager::GraphwarSoldierManager;
    use gw2_rebuild::graphwar_target_manager::GraphwarTargetManager;
    use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;

    struct DirectReplayTarget<'a> {
        core: &'a mut GraphwarGameClient,
    }

    impl ReplayInjectTarget for DirectReplayTarget<'_> {
        fn dispatch_replay_event(&mut self, ev: &EventInfo) {
            self.core.inject_event(ev.event.clone());
        }
        fn process_replay_events(&mut self) {
            while self.core.event_handler.process_next_event().is_some() {}
        }
        fn game_state_byte(&self) -> u8 {
            self.core.game_state_byte()
        }
        fn tick_handler_tick(&self) -> u32 {
            self.core.tick_handler_tick()
        }
        fn set_tick_handler_tick(&mut self, tick: u32) {
            self.core.set_tick_handler_tick(tick);
        }
        fn tick_handler_step(&mut self) {
            self.core.tick_handler_step();
        }
        fn game_client_step(&mut self) {
            self.core.tick();
        }
        fn sync_tick_clock(&mut self) {
            self.core.sync_tick_clock();
        }
        fn tick_handler_base_nanos(&self) -> u32 {
            self.core.tick_handler_base_nanos()
        }
        fn freeze_tick_handler(&mut self) {
            self.core.freeze_tick_handler();
        }
        fn toggle_tick_clock(&mut self) {
            self.core.toggle_tick_clock();
        }
    }

    struct DirectBackendHost;

    impl BackendProcessHost for DirectBackendHost {
        fn process_replay_player(
            &mut self,
            player: &mut GraphwarReplayPlayer,
            core: &mut GraphwarGameClient,
        ) {
            player.process(&mut DirectReplayTarget { core });
        }

        fn process_game_client(&mut self, core: &mut GraphwarGameClient) {
            let _ = core.process();
        }
    }

    let backend = new_backend("DirectRoot");
    let state_events: Rc<RefCell<Vec<GraphwarGameState>>> = Rc::new(RefCell::new(Vec::new()));
    let obs_hits = Rc::new(RefCell::new(0usize));
    let tick_values: Rc<RefCell<Vec<u32>>> = Rc::new(RefCell::new(Vec::new()));
    {
        let states = state_events.clone();
        backend
            .borrow_mut()
            .subscribe_to_event("game_state_info_event", move |ev| {
                if let GraphwarEvent::GameStateInfo(ge::GameStateInfoEvent { game_state }) = ev {
                    states.borrow_mut().push(*game_state);
                }
            });
        let obs = obs_hits.clone();
        backend
            .borrow_mut()
            .subscribe_to_event("add_obstacle_event", move |_| *obs.borrow_mut() += 1);
        let ticks = tick_values.clone();
        backend
            .borrow_mut()
            .subscribe_to_event("tick_event", move |ev| {
                if let GraphwarEvent::Tick(ge::TickEvent { current_tick }) = ev {
                    ticks.borrow_mut().push(*current_tick);
                }
            });
    }

    let pump_backend = |backend: &Rc<RefCell<GraphwarBackend>>,
                        timeout_ms: u64,
                        mut pred: Box<dyn FnMut(&GraphwarGameClient) -> bool>|
     -> bool {
        let mut pump_host = DirectBackendHost;
        let deadline = Instant::now() + Duration::from_millis(timeout_ms);
        while Instant::now() < deadline {
            backend.borrow_mut().process(&mut pump_host);
            if let Some(client) = backend.borrow().client.as_ref() {
                if pred(client) {
                    return true;
                }
            }
            std::thread::sleep(Duration::from_millis(2));
        }
        backend
            .borrow()
            .client
            .as_ref()
            .is_some_and(|c| pred(c))
    };

    // 1. Direct Campaign session via `GraphwarBackend` (ZERO `LiveGameClient`).
    let mut host = LifecycleHost::new(backend.clone(), MockCampaignFile::default());
    let mut state = RootControlState::new();
    state.app_mode = AppMode::Campaign;
    state.selected_level = Some("level_0".to_string());
    state.previous_game_state = None;

    {
        let mut b = backend.borrow_mut();
        b.start_server_with_config(
            None,
            ServerThreadConfig {
                room_name: "Direct Campaign".to_string(),
                seed: Some(make_seed(0xEE00_0001)),
                virtual_clock: false,
                max_sleep_ms: 0,
                ..ServerThreadConfig::default()
            },
        );
        let port = b
            .server
            .as_mut()
            .and_then(GraphwarGameServer::get_server_port)
            .expect("embedded server bound port");
        let addr: SocketAddr = (std::net::Ipv6Addr::LOCALHOST, port).into();
        let mut client = GraphwarGameClient::with_transport::<TcpStream>(
            Some(addr),
            Some(b.player_config.clone()),
            Some(Box::new(|| Some(0))),
        );
        client.start_game_recorder();
        client.connect();
        b.client = Some(client);
        assert!(b.resubscribe_to_events() >= 3);
        let deadline = Instant::now() + Duration::from_secs(5);
        b.setup_level("level_0", |core| {
            assert!(Instant::now() < deadline, "level setup stalled");
            core.process();
        });
    }

    assert!(
        pump_backend(
            &backend,
            4000,
            Box::new(|c| {
                c.get_module::<GraphwarGameStateManager>().borrow().game_state()
                    == GraphwarGameState::WaitingForFunctions
                    && c.get_module::<GraphwarPlanePosManager>().borrow().positions_sorted().len() >= 2
            }),
        ),
        "direct backend campaign level_0 must reach WaitingForFunctions"
    );

    let slope = {
        let b = backend.borrow();
        let c = b.client.as_ref().expect("campaign client active");
        let pos = c.get_module::<GraphwarPlanePosManager>();
        let tgt = c.get_module::<GraphwarTargetManager>();
        let life = c.get_module::<GraphwarLifeManager>();
        let soldiers = c.get_module::<GraphwarSoldierManager>();
        let pm = pos.borrow();
        let tm = tgt.borrow();
        let lm = life.borrow();
        let sm = soldiers.borrow();
        let mut shooter = None;
        let mut target = None;
        for (eid, coords) in pm.positions_sorted() {
            if lm.get_alive(eid) == Some(false) {
                continue;
            }
            if tm.contains(eid) {
                target = Some(coords);
            } else if sm.get_soldier_owner(eid).is_some() {
                shooter = Some(coords);
            }
        }
        let s = shooter.expect("alive campaign shooter");
        let t = target.expect("alive campaign target");
        (t[1] - s[1]) / (t[0] - s[0])
    };
    {
        let mut b = backend.borrow_mut();
        assert!(b.function_text_update(&format!("{slope:.6}*x")));
        b.button_pressed("fire");
    }

    assert!(
        pump_backend(
            &backend,
            10_000,
            Box::new(|c| {
                c.get_module::<GraphwarGameStateManager>().borrow().game_state()
                    == GraphwarGameState::EndingGame
            }),
        ),
        "direct backend shot must finish level_0 in EndingGame"
    );
    process_game_state_transition(&mut state, &mut host, Some(GraphwarGameState::EndingGame));
    assert!(
        host.popups.contains(&Screen::EndGamePopUp),
        "EndingGame in AppMode::Campaign must open EndGamePopUp"
    );
    assert_eq!(
        host.endgame_updates, 1,
        "EndingGame in AppMode::Campaign must call on_update_end_game_pop_up"
    );
    process_game_state_transition(&mut state, &mut host, Some(GraphwarGameState::Setup));
    assert_eq!(host.save_file.writes, vec!["level_0"]);
    assert!(backend.borrow().client.is_none());
    assert!(backend.borrow().server.is_none());

    // 2. Direct Remote Join session via `GraphwarBackend` (reusing persistent subscriptions).
    let mut remote_server = start_server(ServerThreadConfig {
        bind_addr: "127.0.0.1:0".to_string(),
        room_name: "Direct Remote".to_string(),
        seed: Some(make_seed(0xEE00_0002)),
        max_sleep_ms: 0,
        ..ServerThreadConfig::default()
    });
    let remote_addr = ipv4_endpoint(&mut remote_server);
    state_events.borrow_mut().clear();
    {
        let mut b = backend.borrow_mut();
        let mut client = GraphwarGameClient::with_transport::<TcpStream>(
            Some(remote_addr),
            Some(b.player_config.clone()),
            Some(Box::new(|| Some(0))),
        );
        client.start_game_recorder();
        client.connect();
        b.client = Some(client);
        assert!(b.resubscribe_to_events() >= 3);
    }
    assert!(
        pump_backend(
            &backend,
            3000,
            Box::new(|c| {
                c.get_module::<GraphwarGameStateManager>().borrow().game_state()
                    == GraphwarGameState::Setup
                    && c
                        .get_module::<GraphwarLocalPlayerManager>()
                        .borrow()
                        .my_player_id()
                        .is_some()
            }),
        ),
        "direct backend remote client must connect and receive Setup"
    );
    assert!(
        state_events.borrow().contains(&GraphwarGameState::Setup),
        "persistent backend subscription must receive remote Setup event"
    );
    backend.borrow_mut().stop_client();
    remote_server.stop();
    assert!(backend.borrow().client.is_none());

    // 3. Direct Replay start + forward seek + rewind + `resubscribe_to_events()` + 0 campaign saves.
    *obs_hits.borrow_mut() = 0;
    tick_values.borrow_mut().clear();
    let replay_events = build_synthetic_campaign_victory_replay();
    {
        let mut b = backend.borrow_mut();
        let len = replay_events.len();
        b.start_client_to_replay(replay_events, |core| DirectReplayTarget { core });
        let player = b.replay.as_ref().unwrap();
        assert_eq!(player.events.len(), len);
        assert_eq!(Some(&player.tick), player.checkpoints.first());
        assert!(b.is_replay_active());
        assert!(b.is_paused());
    }
    assert_eq!(*obs_hits.borrow(), 2);

    // Seek forward to explosion+9 checkpoint (tick 29, ExecutingResults), then to final tick 30 (EndingGame).
    backend
        .borrow_mut()
        .go_to_next_replay_checkpoint(|core| DirectReplayTarget { core });
    {
        let b = backend.borrow();
        let c = b.client.as_ref().expect("replay client active");
        assert_eq!(
            c.get_module::<GraphwarGameStateManager>().borrow().game_state(),
            GraphwarGameState::ExecutingResults
        );
        assert_eq!(c.get_module::<GraphwarTickHandler>().borrow().current_tick(), 29);
    }
    backend
        .borrow_mut()
        .go_to_next_replay_checkpoint(|core| DirectReplayTarget { core });
    {
        let mut b = backend.borrow_mut();
        let GraphwarBackend { replay, client, .. } = &mut *b;
        let mut target = DirectReplayTarget {
            core: client.as_mut().unwrap(),
        };
        replay.as_mut().unwrap().process(&mut target);
        target.process_replay_events();
    }
    {
        let b = backend.borrow();
        let c = b.client.as_ref().expect("replay client active");
        assert_eq!(
            c.get_module::<GraphwarGameStateManager>().borrow().game_state(),
            GraphwarGameState::EndingGame
        );
        assert!(c.get_module::<GraphwarTickHandler>().borrow().current_tick() >= 30);
    }

    // Rewind by rebuilding `backend.client` + calling `resubscribe_to_events()` (matching Root rewind).
    let old_gsm = {
        let b = backend.borrow();
        Rc::downgrade(&b.client.as_ref().unwrap().get_module::<GraphwarGameStateManager>())
    };
    *obs_hits.borrow_mut() = 0;
    tick_values.borrow_mut().clear();
    {
        let mut b = backend.borrow_mut();
        b.client = Some(GraphwarGameClient::new(None, Some(b.player_config.clone())));
        assert!(b.resubscribe_to_events() >= 3);
        let GraphwarBackend { replay, client, .. } = &mut *b;
        let player = replay.as_mut().unwrap();
        let core = client.as_mut().unwrap();
        player.cursor = None;
        player.tick = 0;
        let mut target = DirectReplayTarget { core };
        player.go_to_first_checkpoint(&mut target);
    }
    assert!(old_gsm.upgrade().is_none(), "old manager must drop on direct backend rewind");
    assert_eq!(*obs_hits.borrow(), 2, "resubscribed obstacle callback must fire once per obstacle");
    {
        let ticks = tick_values.borrow();
        assert!(!ticks.is_empty());
        for pair in ticks.windows(2) {
            assert!(pair[1] > pair[0], "strictly increasing tick_event after direct rewind: {ticks:?}");
        }
    }

    // Replay exit must never trigger extra campaign writes or EndGamePopUp.
    host.popups.clear();
    host.endgame_updates = 0;
    state.app_mode = AppMode::Replay;
    state.selected_level = None;
    process_game_state_transition(&mut state, &mut host, Some(GraphwarGameState::EndingGame));
    assert!(
        !host.popups.contains(&Screen::EndGamePopUp),
        "EndingGame in AppMode::Replay must keep EndGamePopUp hidden (Linux 2.0.60 0x3a6f50..0x3a6f5e)"
    );
    assert_eq!(
        host.endgame_updates, 0,
        "EndingGame in AppMode::Replay must not call on_update_end_game_pop_up"
    );
    process_game_state_transition(&mut state, &mut host, Some(GraphwarGameState::Setup));
    assert_eq!(
        host.save_file.writes,
        vec!["level_0"],
        "replay teardown must not add any campaign save writes"
    );
    backend.borrow_mut().stop_client();
    assert!(backend.borrow().client.is_none());
    assert!(!backend.borrow().is_replay_active());
}
