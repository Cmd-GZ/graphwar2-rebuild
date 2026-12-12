//! One test process isolates the process counter from unrelated Rust tests.
use gw2_rebuild::game::GraphwarGameStateManager;
use gw2_rebuild::graphwar_backend::GraphwarBackend;
use gw2_rebuild::graphwar_color_manager::{GraphwarColorManager, SeqRng};
use gw2_rebuild::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_game_state_manager::ManagerBytes;
use gw2_rebuild::graphwar_graphics_manager::GraphwarGraphicsManager;
use gw2_rebuild::graphwar_id_maker::GraphwarIdMaker;
use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
use gw2_rebuild::graphwar_remote_event_handler::{
    ModuleContainerClientRemoteHost, queued_event_to_graphwar_event,
};
use gw2_rebuild::graphwar_soldier_manager::SoldierTable;
use gw2_rebuild::graphwar_target_manager::GraphwarTargetManager;
use gw2_rebuild::graphwar_team_manager::{GraphwarTeam, TeamTable};
use gw2_rebuild::turnstate::GameState;
use serde_json::Value;

#[test]
fn process_counter_and_linux_creation_sequence() {
    let mut backend = GraphwarBackend::new();
    assert!(!backend.subscribe_to_event("tick_event"));
    assert_eq!(backend.subscriptions.get(&1).unwrap(), "tick_event");
    let client = GraphwarGameClient::new(None, None, || None);
    let subs: usize = client
        .event_handler
        .subscribers()
        .iter()
        .map(|(_, count)| count)
        .sum();
    let mut state = ManagerBytes::default();
    assert_eq!(state.allocate_entity_id(), 2 + subs as u32);
    assert_eq!(GraphwarIdMaker::get_unique_id(), 3 + subs as u32);

    let rows: Vec<Value> = include_str!("../fixtures/id_maker_truth.jsonl")
        .lines()
        .map(|line| serde_json::from_str(line).unwrap())
        .collect();
    for seed in [70, u32::MAX - 1] {
        let (container, mut host) = ModuleContainerClientRemoteHost::with_live_server_modules();
        let modules = container.borrow();
        let gsm = modules.get_module::<GraphwarGameStateManager>().unwrap();
        let players = modules.get_module::<GraphwarPlayerManager>().unwrap();
        let soldiers = modules.get_module::<SoldierTable>().unwrap();
        let targets = modules.get_module::<GraphwarTargetManager>().unwrap();
        let teams = modules.get_module::<TeamTable>().unwrap();
        let colors = modules.get_module::<GraphwarColorManager>().unwrap();
        let graphics = modules.get_module::<GraphwarGraphicsManager>().unwrap();
        let effects = modules.get_module::<GraphwarEntityEffectManager>().unwrap();
        let mut rng = SeqRng::default();
        host.gsm_bits_mut().id_cursor = Some(seed);
        host.event_queue().borrow_mut().drain_entries();
        let mut count = 0;
        for row in rows.iter().skip_while(|r| r["seed"] != seed) {
            if count > 0 && row.get("seed").is_some() {
                break;
            }
            let arg = || row["arg"].as_u64().unwrap() as u32;
            assert_eq!(row["before"], host.gsm_bits().id_cursor.unwrap());
            let start = row["fn"] == "0x46f690";
            match row["fn"].as_str().unwrap() {
                "0x4739c0" => {
                    let state = if count == 0 {
                        GameState::Connecting
                    } else {
                        GameState::Setup
                    };
                    gsm.borrow_mut().request_new_player(
                        host.gsm_bits_mut(),
                        state,
                        &mut players.borrow_mut(),
                        &mut teams.borrow_mut(),
                        &mut colors.borrow_mut(),
                        arg(),
                        &mut rng,
                    );
                }
                "0x474a10" => {
                    gsm.borrow_mut().add_soldier_to_player(
                        host.gsm_bits_mut(),
                        &mut soldiers.borrow_mut(),
                        &mut teams.borrow_mut(),
                        &mut graphics.borrow_mut(),
                        &mut effects.borrow_mut(),
                        arg(),
                    );
                }
                "0x46f310" => {
                    let id = gsm.borrow_mut().add_target(
                        host.gsm_bits_mut(),
                        &mut targets.borrow_mut(),
                        &mut teams.borrow_mut(),
                        &mut graphics.borrow_mut(),
                        &mut effects.borrow_mut(),
                        GraphwarTeam::from_byte(arg() as u8).unwrap(),
                    );
                    assert_eq!(row["before"], id);
                }
                "0x46f690" => {
                    let plan = host.execute_start_game();
                    assert_eq!(row["before"], plan.sync_connection_id);
                }
                _ => panic!("unknown entry {row}"),
            }
            assert_eq!(row["after"], host.gsm_bits().id_cursor.unwrap());
            let mut got: Vec<Value> = host
                .event_queue()
                .borrow_mut()
                .drain_entries()
                .iter()
                .take(if start { 2 } else { usize::MAX })
                .map(|entry| {
                    let wire = queued_event_to_graphwar_event(entry).unwrap();
                    serde_json::from_slice(&wire.serialize().unwrap()).unwrap()
                })
                .collect();
            let mut expected = row["stream"].as_array().unwrap().clone();
            // Only the entity_id and event order are compared for randomly chosen colors.
            for event in got.iter_mut().chain(&mut expected) {
                if let Some(rgb) = event.get_mut("ColorInfo") {
                    rgb.as_object_mut().unwrap().remove("color").unwrap();
                }
            }
            assert_eq!(got, expected, "seed {seed} operation {count}");
            count += 1;
        }
        assert_eq!(count, 30);
    }
}
