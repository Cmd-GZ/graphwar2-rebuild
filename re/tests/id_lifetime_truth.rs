//! Multi-match ID counter conservation, subscription lifetime, and 446/450/451 drift mechanism tests.
//!
//! Verifies the recovered Rust implementation against the Linux 2.0.60 lifecycle model documented in
//! `re/docs/id-lifetime.md`:
//! - 19 persistent `GraphwarBackend` subscriptions + per-room 88 server + 101 client + 19 forwarder
//!   subscriptions (`208` `event_sub` per local room, `88` `event_sub` per replay session).
//! - Same-room rematches preserve players/soldiers and subscriptions, advancing only `start_sync_conn`
//!   and in-match effects.
//! - Mid-match and post-match room teardowns allocate `0` or `+alive_with_pos` hidden
//!   `EffectType::Death` IDs depending on `GraphwarEventHandler`'s `HashMap` dispatch order between
//!   `GraphwarGameStateManager::handle_entity_removed_event` and
//!   `GraphwarSoldierManager::handle_entity_removed_event`, reproducing the historical Match 2
//!   soldier starts `446`, `450`, and `451`.
//! - Non-server clients (`is_server == false`) also execute the `Death` effect allocation path on
//!   `EntityRemoved(player_id)`, matching Linux 2.0.60 (`0x476c8f` precedes `0x476dc0`).
//! - Counter conservation holds modulo `2^32` across `u32::MAX -> 0` wraparound.

#[path = "support/server_io.rs"]
mod server_io;

use std::cell::RefCell;
use std::rc::Rc;
use std::sync::{Arc, Mutex};

use gw2_rebuild::_scaffold::id_probe::IdProbe;
use gw2_rebuild::graphwar_backend::GraphwarBackend;
use gw2_rebuild::graphwar_effect_manager::{EffectType, GraphwarEffectManager};
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_game_server::GameServerData;
use gw2_rebuild::graphwar_game_state_manager::{GraphwarGameState, GraphwarGameStateManager};
use gw2_rebuild::graphwar_id_maker::GraphwarIdMaker;
use gw2_rebuild::graphwar_game_info::GameInfo;
use gw2_rebuild::graphwar_life_manager::LifeState;
use gw2_rebuild::graphwar_module_container::GraphwarModuleContainer;
use gw2_rebuild::graphwar_plane_pos_manager::{GraphwarPlanePosManager, PosDef};
use gw2_rebuild::graphwar_replay_player::NoInjectTarget;
use server_io::Listener;

/// The exact 19 startup `GraphwarBackend::subscribe_to_event` names observed in Linux 2.0.60.
const STARTUP_BACKEND_EVENTS: [&str; 19] = [
    "pos_info_event",
    "life_info_event",
    "entity_removed_event",
    "skin_graphics_info_event",
    "face_graphics_info_event",
    "hat_graphics_info_event",
    "effect_info_event",
    "tick_event",
    "add_obstacle_event",
    "destroy_obstacle_event",
    "clear_obstacles_event",
    "game_state_info_event",
    "chat_message_event",
    "function_info_event",
    "function_fire_event",
    "effect_info_event",
    "soldier_info_event",
    "entity_removed_event",
    "game_state_info_event",
];

fn assemble_test_server() -> GameServerData {
    let mut data = GameServerData::new(
        Rc::new(RefCell::new(GraphwarModuleContainer::new())),
        Arc::new(Mutex::new(false)),
        Arc::new(Mutex::new(GameInfo::default())),
    );
    data.assemble(Listener::default(), false);
    data
}

fn register_startup_backend_subs(backend: &mut GraphwarBackend) {
    for name in STARTUP_BACKEND_EVENTS {
        assert!(!backend.subscribe_to_event(name, |_| {}));
    }
}

fn populate_two_players_four_soldiers(data: &mut GameServerData, conn_id: u32) -> (Vec<u32>, Vec<u32>) {
    let gsm = data
        .modules
        .borrow()
        .get_module::<GraphwarGameStateManager>()
        .unwrap();
    // Simulate accepted connection entering Setup.
    data.event_queue
        .borrow_mut()
        .add_event(GraphwarEvent::NewConnection(ge::NewConnectionEvent {
            connection_id: conn_id,
        }));
    data.event_handler.process_events();

    let p0 = gsm.borrow_mut().request_new_player(conn_id).unwrap();
    gsm.borrow_mut().add_soldier_to_player(p0);
    gsm.borrow_mut().add_soldier_to_player(p0);
    let p1 = gsm.borrow_mut().request_new_player(conn_id).unwrap();
    gsm.borrow_mut().add_soldier_to_player(p1);
    gsm.borrow_mut().add_soldier_to_player(p1);
    data.event_handler.process_events();

    let soldiers_mod = data
        .modules
        .borrow()
        .get_module::<gw2_rebuild::graphwar_soldier_manager::SoldierTable>()
        .unwrap();
    let mut soldiers: Vec<u32> = soldiers_mod.borrow().get_all_soldiers().copied().collect();
    soldiers.sort_unstable();
    (vec![p0, p1], soldiers)
}

#[test]
fn boot_and_room_subscription_accounting() {
    let ids = IdProbe::install(1);
    let mut backend = GraphwarBackend::default();

    // Boot: 19 persistent backend subscriptions (IDs 1..=19).
    register_startup_backend_subs(&mut backend);
    assert_eq!(ids.cursor(), 20);
    assert_eq!(backend.subscription_names().len(), 19);

    // Room 1: 88 server + 69 client + 32 recorder + 19 resubscribe = 208 event_sub -> next 228.
    let srv1 = assemble_test_server();
    assert_eq!(ids.cursor(), 20 + 88);
    let mut cli1 = GraphwarGameClient::new(None, None);
    assert_eq!(ids.cursor(), 20 + 88 + 69);
    cli1.start_game_recorder();
    assert_eq!(ids.cursor(), 20 + 88 + 69 + 32);
    backend.client = Some(cli1);
    assert_eq!(backend.resubscribe_to_events(), 19);
    assert_eq!(ids.cursor(), 228);

    // Stopping client & dropping server preserves the 19 backend subscriptions (0 new IDs).
    backend.stop_client();
    drop(srv1);
    assert_eq!(ids.cursor(), 228);
    assert_eq!(
        backend.subscription_names().iter().map(|(id, _)| *id).collect::<Vec<_>>(),
        (1..=19).collect::<Vec<_>>()
    );

    // Replay session: 69 client + 19 resubscribe = 88 event_sub (no 32-sub recorder).
    // Checkpoint navigation (next/prev/first) allocates 0 IDs.
    let before_replay = ids.cursor();
    backend.start_client_to_replay(vec![], |_| NoInjectTarget);
    assert_eq!(ids.cursor(), before_replay + 88);
    let after_replay_open = ids.cursor();
    backend.go_to_next_replay_checkpoint(|_| NoInjectTarget);
    backend.go_to_previous_replay_checkpoint(|_| NoInjectTarget);
    backend.go_to_first_replay_checkpoint(|_| NoInjectTarget);
    assert_eq!(ids.cursor(), after_replay_open);
    backend.stop_client();
    assert_eq!(ids.cursor(), after_replay_open);
}

#[test]
fn same_room_rematch_preserves_entities_and_subscriptions() {
    let ids = IdProbe::install(1);
    let mut backend = GraphwarBackend::default();
    register_startup_backend_subs(&mut backend);

    let mut srv = assemble_test_server();
    let mut cli = GraphwarGameClient::new(None, None);
    cli.start_game_recorder();
    backend.client = Some(cli);
    backend.resubscribe_to_events();
    let conn_id = GraphwarIdMaker::get_unique_id();
    assert_eq!(conn_id, 228);

    let (players, soldiers) = populate_two_players_four_soldiers(&mut srv, conn_id);
    assert_eq!(players, vec![229, 232]);
    assert_eq!(soldiers, vec![230, 231, 233, 234]);
    assert_eq!(ids.cursor(), 235);

    let gsm = srv
        .modules
        .borrow()
        .get_module::<GraphwarGameStateManager>()
        .unwrap();

    // Run 3 consecutive matches in the same room (EndingGame -> Setup -> start_game).
    for match_idx in 0..3u32 {
        let before_start = ids.cursor();
        gsm.borrow_mut().start_game();
        srv.event_handler.process_events();
        // Only +1 ID for start_game's synthetic sync connection.
        assert_eq!(ids.cursor(), before_start + 1);
        assert_eq!(gsm.borrow().game_state(), GraphwarGameState::WaitingForFunctions);

        // Transition to EndingGame and back to Setup (same room, no teardown).
        gsm.borrow_mut().set_state(GraphwarGameState::EndingGame);
        srv.event_handler.process_events();
        gsm.borrow_mut().set_state(GraphwarGameState::Setup);
        srv.event_handler.process_events();
        assert_eq!(ids.cursor(), before_start + 1, "match {match_idx} state cycle leaked IDs");
    }

    // All entities still carry their original IDs from Match 1.
    let soldiers_mod = srv
        .modules
        .borrow()
        .get_module::<gw2_rebuild::graphwar_soldier_manager::SoldierTable>()
        .unwrap();
    let mut remaining: Vec<u32> = soldiers_mod.borrow().get_all_soldiers().copied().collect();
    remaining.sort_unstable();
    assert_eq!(remaining, vec![230, 231, 233, 234]);
    assert_eq!(ids.cursor(), 238);
}

#[test]
fn historical_446_450_451_mechanism_and_setup_ablation() {
    let ids = IdProbe::install(1);

    // 1. Ablation: exiting in Setup BEFORE start_game (no PosInfo) never allocates effect_remove_death,
    // regardless of HashMap callback order across 16 independent server instances.
    for _ in 0..16 {
        let mut srv = assemble_test_server();
        let conn = GraphwarIdMaker::get_unique_id();
        populate_two_players_four_soldiers(&mut srv, conn);
        let before_shutdown = ids.cursor();
        let gsm = srv
            .modules
            .borrow()
            .get_module::<GraphwarGameStateManager>()
            .unwrap();
        gsm.borrow_mut().remove_all_players();
        srv.event_handler.process_events();
        assert_eq!(
            ids.cursor(),
            before_shutdown,
            "Setup exit before start_game must allocate 0 death effects"
        );
    }

    // 2. Mid-match exit with 0 shots: observe BOTH HashMap outcomes (+0 -> m2 soldiers 446..450
    // and +4 -> m2 soldiers 450..454) when soldiers are alive and have PosInfo.
    let mut saw_zero = false;
    let mut saw_four = false;
    for _ in 0..64 {
        let mut srv = assemble_test_server();
        let conn = GraphwarIdMaker::get_unique_id();
        let (_players, soldiers) = populate_two_players_four_soldiers(&mut srv, conn);
        let pos = srv
            .modules
            .borrow()
            .get_module::<GraphwarPlanePosManager>()
            .unwrap();
        for (i, &sid) in soldiers.iter().enumerate() {
            pos.borrow_mut().set_position(
                sid,
                PosDef {
                    pos_x: -10.0 + (i as f64) * 5.0,
                    pos_y: 0.0,
                    radius: 0.5,
                },
            );
        }
        let gsm = srv
            .modules
            .borrow()
            .get_module::<GraphwarGameStateManager>()
            .unwrap();
        gsm.borrow_mut().start_game();
        srv.event_handler.process_events();

        let before_shutdown = ids.cursor();
        gsm.borrow_mut().remove_all_players();
        srv.event_handler.process_events();
        let delta = ids.cursor().wrapping_sub(before_shutdown);
        match delta {
            0 => saw_zero = true,
            4 => saw_four = true,
            other => panic!("unexpected 0-shot shutdown death-effect delta: {other}"),
        }
        if saw_zero && saw_four {
            break;
        }
    }
    assert!(saw_zero && saw_four, "expected both HashMap orders (saw_zero={saw_zero}, saw_four={saw_four})");

    // 3. Mid-match exit after 1 shot hitting h in {0, 1, 2} soldiers (with death applied):
    // When GSM beats SoldierManager on shutdown, total match-1 effect allocations satisfy
    // 1 (explosion) + h (hit effects) + (4 - h) (shutdown death effects) == 5 -> Match 2 soldier 0 = 451.
    for hits in 0..=2usize {
        let mut saw_invariant_five = false;
        for _ in 0..64 {
            let mut srv = assemble_test_server();
            let conn = GraphwarIdMaker::get_unique_id();
            let (_players, soldiers) = populate_two_players_four_soldiers(&mut srv, conn);
            let pos = srv
                .modules
                .borrow()
                .get_module::<GraphwarPlanePosManager>()
                .unwrap();
            for (i, &sid) in soldiers.iter().enumerate() {
                pos.borrow_mut().set_position(
                sid,
                PosDef {
                    pos_x: -10.0 + (i as f64) * 5.0,
                    pos_y: 0.0,
                    radius: 0.5,
                },
            );
            }
            let gsm = srv
                .modules
                .borrow()
                .get_module::<GraphwarGameStateManager>()
                .unwrap();
            gsm.borrow_mut().start_game();
            srv.event_handler.process_events();

            let after_start = ids.cursor();
            let effects = srv
                .modules
                .borrow()
                .get_module::<GraphwarEffectManager>()
                .unwrap();
            let life = srv.modules.borrow().get_module::<LifeState>().unwrap();
            // 1 trajectory endpoint explosion + `hits` hit effects (killing `hits` soldiers).
            effects.borrow_mut().add_new_effect((0.0, 0.0), EffectType::Explosion, 100);
            for &sid in &soldiers[..hits] {
                effects.borrow_mut().add_new_effect((0.0, 0.0), EffectType::Death, 100);
                life.borrow_mut().set_alive(sid, false, Some(100));
            }
            srv.event_handler.process_events();

            gsm.borrow_mut().remove_all_players();
            srv.event_handler.process_events();
            let total_effects = ids.cursor().wrapping_sub(after_start);
            let expected_if_gsm_first = 1 + hits as u32 + (4 - hits as u32);
            let expected_if_soldier_first = 1 + hits as u32;
            assert!(
                total_effects == expected_if_gsm_first || total_effects == expected_if_soldier_first,
                "hits={hits} produced unexpected effect delta {total_effects}"
            );
            if total_effects == 5 {
                saw_invariant_five = true;
                break;
            }
        }
        assert!(saw_invariant_five, "failed to observe +5 invariant for hits={hits}");
    }
}

#[test]
fn client_side_entity_removed_also_allocates_death_effects() {
    let ids = IdProbe::install(1);
    let mut saw_zero = false;
    let mut saw_two = false;

    for _ in 0..64 {
        let mut cli = GraphwarGameClient::new(None, None);
        // Client GSM has is_server == false.
        let gsm = cli.get_module::<GraphwarGameStateManager>();
        assert!(!gsm.borrow().is_server);

        // Simulate receiving remote player 233 + two living positioned soldiers 234, 235 over TCP.
        cli.inject_event(GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
            player_id: 233,
            connection_id: 232,
        }));
        for sid in [234, 235] {
            cli.inject_event(GraphwarEvent::SoldierInfo(ge::SoldierInfoEvent {
                soldier_id: sid,
                player_id: 233,
            }));
            cli.inject_event(GraphwarEvent::PosInfo(ge::PosInfoEvent {
                entity_id: sid,
                pos_x: 5.0,
                pos_y: 1.0,
                radius: 0.5,
            }));
            cli.inject_event(GraphwarEvent::LifeInfo(ge::LifeInfoEvent {
                entity_id: sid,
                alive: true,
            }));
        }
        cli.event_handler.process_events();

        let before = ids.cursor();
        cli.inject_event(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 233,
        }));
        cli.event_handler.process_events();
        let delta = ids.cursor().wrapping_sub(before);
        match delta {
            0 => saw_zero = true,
            2 => saw_two = true,
            other => panic!("unexpected client-side effect_remove_death delta: {other}"),
        }
        if saw_zero && saw_two {
            break;
        }
    }
    assert!(
        saw_zero && saw_two,
        "expected both client-side HashMap orders (saw_zero={saw_zero}, saw_two={saw_two})"
    );
}

#[test]
fn u32_wraparound_conservation_across_consecutive_rooms() {
    let start = u32::MAX - 50;
    let ids = IdProbe::install(start);
    let mut backend = GraphwarBackend::default();
    register_startup_backend_subs(&mut backend); // +19
    let srv1 = assemble_test_server(); // +88 (wraps across u32::MAX -> 0!)
    let mut cli1 = GraphwarGameClient::new(None, None); // +69
    cli1.start_game_recorder(); // +32
    backend.client = Some(cli1);
    let resub1 = backend.resubscribe_to_events() as u32; // +19
    assert_eq!(resub1, 19);
    let expected_after_r1 = start.wrapping_add(19 + 88 + 69 + 32 + 19);
    assert_eq!(ids.cursor(), expected_after_r1);

    backend.stop_client();
    drop(srv1);

    // Room 2 wraps cleanly with exact conservation.
    let srv2 = assemble_test_server(); // +88
    let mut cli2 = GraphwarGameClient::new(None, None); // +69
    cli2.start_game_recorder(); // +32
    backend.client = Some(cli2);
    assert_eq!(backend.resubscribe_to_events(), 19); // +19
    let expected_after_r2 = expected_after_r1.wrapping_add(88 + 69 + 32 + 19);
    assert_eq!(ids.cursor(), expected_after_r2);
    backend.stop_client();
    drop(srv2);
}

#[test]
fn committed_dual_binary_ledger_satisfies_conservation_and_parity() {
    let raw = include_str!("../fixtures/id_lifetime_ledger.jsonl");
    assert!(!raw.contains("/home/") && !raw.contains(".agent-work"));
    let rows: Vec<serde_json::Value> = raw
        .lines()
        .filter(|l| !l.trim().is_empty())
        .map(|l| serde_json::from_str(l).unwrap())
        .collect();
    assert_eq!(rows.len(), 67);

    let mut instrumented = 0usize;
    let mut uninstrumented = 0usize;
    for row in &rows {
        assert_eq!(row["saw_done"], true, "row {}", row["run_id"]);
        if row["instrumented"] == true {
            instrumented += 1;
            assert_eq!(row["conservation_ok"], true, "row {}", row["run_id"]);
            assert_eq!(row["backend_sub_count"], 19, "row {}", row["run_id"]);
            let final_id = row["counter_final"].as_u64().unwrap();
            let total = row["total_allocs"].as_u64().unwrap();
            let cat_sum: u64 = row["totals_by_cat"]
                .as_object()
                .unwrap()
                .values()
                .map(|v| v.as_u64().unwrap())
                .sum();
            assert_eq!(cat_sum, total);
            assert_eq!(total + 1, final_id);
        } else {
            uninstrumented += 1;
            assert_eq!(row["replays"].as_array().unwrap().len(), 3);
        }
    }
    assert_eq!(instrumented, 57);
    assert_eq!(uninstrumented, 10);
}

