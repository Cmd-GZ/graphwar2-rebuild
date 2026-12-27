//! Linux 0x47a720 → 0x478fc0 → 原版事件泵 / std mpsc。由
//! tools/computer_player_oracle.py 产生外部真值，仅控制线程完成的时间与返回种群。

use gw2_rebuild::math_function::MathFunction;
use gw2_rebuild::_scaffold::rng::ChaCha12;
use gw2_rebuild::_scaffold::offline_evolution::ComputerFunctionThread;
use gw2_rebuild::graphwar_computer_player_manager::{
    BotParams, ComputerPlayers, NewBot, SUBSCRIBED_EVENTS,
};
use gw2_rebuild::graphwar_event_handler::GraphwarEventHandler;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::graphwar_function_evolutionator::FunctionResult;
use gw2_rebuild::graphwar_mode_manager::{FunctionMode, GraphwarModeManager};
use gw2_rebuild::graphwar_obstacle_manager::GraphwarObstacleManager;
use gw2_rebuild::graphwar_remote_event_handler::assemble_remote_modules;
use gw2_rebuild::Token;
use serde_json::{json, Value};
use std::{cell::RefCell, collections::BTreeMap, rc::Rc};

fn individual(i: &FunctionResult) -> Value {
    let [token] = i.function.tokens() else {
        panic!("{i:?}")
    };
    json!([
        token.tag() as u64,
        token.value(),
        i.score,
        i.dist,
        i.hits,
        i.esi
    ])
}

fn population(p: &[FunctionResult]) -> Vec<Value> {
    p.iter().map(individual).collect()
}

fn params(p: BotParams) -> [u32; 4] {
    [p.level, p.elite_count, p.per_slot_individuals, p.limit]
}

fn snapshot(bots: &ComputerPlayers) -> Vec<Value> {
    let mut entries = Vec::new();
    for (id, bot) in bots.iter() {
        let mut soldiers = Vec::new();
        for (&sid, slot) in &bot.soldiers {
            soldiers.push(json!([
                sid,
                individual(&slot.winner),
                population(&slot.population),
                slot.through_obstacles
            ]));
        }
        soldiers.sort_by_key(|e| e[0].as_u64());
        entries.push(json!([
            id,
            params(bot.params),
            bot.state(),
            bot.thread.as_ref().map(|t| t.soldier_id),
            soldiers
        ]));
    }
    entries.sort_by_key(|e| e[0].as_u64());
    entries
}

fn request(event: &GraphwarEvent) -> Value {
    use GraphwarEvent::*;
    let tag = event.wire_tag();
    let encoded: Value = serde_json::from_slice(&event.serialize().unwrap()).unwrap();
    match event {
        NameRequest(ge::NameRequestEvent { entity_id, name }) => json!([tag, entity_id, name]),
        SkinGraphicsRequest(ge::SkinGraphicsRequestEvent {
            entity_id,
            graphics_str,
        })
        | FaceGraphicsRequest(ge::FaceGraphicsRequestEvent {
            entity_id,
            graphics_str,
        })
        | HatGraphicsRequest(ge::HatGraphicsRequestEvent {
            entity_id,
            graphics_str,
        }) => json!([tag, entity_id, graphics_str]),
        RankRequest(ge::RankRequestEvent { entity_id, rank }) => json!([tag, entity_id, rank]),
        FunctionUpdateRequest(ge::FunctionUpdateRequestEvent {
            player_id,
            function,
        }) => {
            assert_eq!(
                encoded,
                json!({"FunctionUpdateRequest":{"player_id":player_id,"function":function}})
            );
            json!([tag, player_id, function])
        }
        FunctionFireRequest(ge::FunctionFireRequestEvent { player_id }) => {
            assert_eq!(
                encoded,
                json!({"FunctionFireRequest":{"player_id":player_id}})
            );
            json!([tag, player_id])
        }
        _ => panic!("unexpected request {event:?}"),
    }
}

#[test]
fn callbacks_and_channel_match_linux() {
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let modules = assemble_remote_modules(queue.clone());
    let obstacles = modules
        .borrow()
        .get_module::<GraphwarObstacleManager>()
        .unwrap();
    let mode = modules
        .borrow()
        .get_module::<GraphwarModeManager>()
        .unwrap();
    let mask: Vec<u8> = (0..600000).map(|i| i as u8).collect();
    obstacles
        .borrow()
        .data
        .lock()
        .unwrap()
        .cells
        .clone_from(&mask);
    let mut handler = GraphwarEventHandler::new(queue.clone());
    let pending = Rc::new(RefCell::new(BTreeMap::new()));
    let senders = pending.clone();
    let spawned = Rc::new(RefCell::new(Value::Null));
    let record = spawned.clone();
    let worker = move |job: ComputerFunctionThread| {
        assert_eq!(job.mask.as_slice(), mask.as_slice());
        *record.borrow_mut() = json!({
            "player":job.turn.player_id,"soldier":job.turn.soldier_id,
            "params":params(job.params),"mode":job.mode as u8,
            "through":job.through_obstacles,"population":population(&job.population)
        });
        assert!(senders
            .borrow_mut()
            .insert(job.turn.player_id, job.sender)
            .is_none());
        Some(std::thread::spawn(|| {}))
    };
    let bots = ComputerPlayers::new(&mut handler, queue.clone(), Rc::downgrade(&modules));
    let _worker = gw2_rebuild::_scaffold::offline_evolution::WorkerProbe::attach(&bots, worker);
    modules.borrow_mut().add_module(bots.clone());
    for (name, _) in SUBSCRIBED_EVENTS {
        assert_eq!(handler.subscriber_count(name), 1);
    }
    let posted = Rc::new(RefCell::new(Vec::new()));
    for name in [
        "name_request_event",
        "skin_graphics_request_event",
        "face_graphics_request_event",
        "hat_graphics_request_event",
        "rank_request_event",
        "function_update_request_event",
        "function_fire_request_event",
    ] {
        let output = posted.clone();
        handler.subscribe_to_event(name, Box::new(move |event| {
            output.borrow_mut().push(request(event));
        }));
    }

    let mut rng = ChaCha12::from_seed(&std::array::from_fn(|i| i as u8));
    for (index, line) in include_str!("../fixtures/computer_player_truth.jsonl")
        .lines()
        .enumerate()
    {
        let expected: Value = serde_json::from_str(line).unwrap();
        let action = &expected["do"];
        let arg = |i: usize| action[i].as_u64().unwrap() as u32;
        let running: Vec<_> = bots
            .borrow()
            .iter()
            .filter(|(_, b)| !b.can_think())
            .map(|(id, _)| id)
            .collect();
        match action[0].as_str().unwrap() {
            "add" => {
                let word = rng.next_u64();
                assert_eq!(expected["random_word"], word);
                bots.borrow_mut().add_with_name_word(
                    NewBot::with_params(arg(1), arg(2), arg(3), arg(4), arg(5)),
                    word,
                );
            }
            "turn" => {
                mode.borrow_mut().function_mode = match arg(3) {
                    0 => FunctionMode::NormalFunction,
                    1 => FunctionMode::DiffEqFunction,
                    _ => unreachable!(),
                };
                queue.borrow_mut().add_event(GraphwarEvent::TurnInfo(ge::TurnInfoEvent {
                    player_id: arg(1),
                    soldier_id: arg(2),
                }));
            }
            "tick" => queue.borrow_mut().add_event(GraphwarEvent::Tick(ge::TickEvent {
                current_tick: arg(1),
            })),
            "remove" => queue
                .borrow_mut()
                .add_event(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: arg(1) })),
            "send" => {
                let tx = pending.borrow_mut().remove(&arg(1)).unwrap();
                let first = FunctionResult {
                    function: MathFunction::from_tokens(vec![Token::CONST(action[2].as_f64().unwrap())]),
                    score: 12.5,
                    dist: 10.,
                    hits: action[3].as_i64().unwrap() as u32,
                    esi: arg(4),
                };
                let second = FunctionResult {
                    function: MathFunction::from_tokens(vec![Token::VAR_X]),
                    score: 500.,
                    dist: 3.,
                    hits: 0,
                    esi: 0,
                };
                assert_eq!(tx.send(vec![first, second]).is_ok(), expected["delivered"]);
            }
            _ => panic!("unknown operation {action}"),
        }
        handler.process_events();
        assert_eq!(
            std::mem::take(&mut *spawned.borrow_mut()),
            expected["spawn"],
            "spawn {index}"
        );
        assert_eq!(
            json!(std::mem::take(&mut *posted.borrow_mut())),
            expected["posted"],
            "posted {index}"
        );
        let bots = bots.borrow();
        let joined: Vec<_> = running
            .into_iter()
            .filter(|&id| bots.get(id).is_some_and(|b| b.can_think()))
            .collect();
        assert_eq!(
            json!(joined),
            expected.get("joined").cloned().unwrap_or_else(|| json!([])),
            "join {index}"
        );
        assert_eq!(
            json!(snapshot(&bots)),
            expected["bots"],
            "state {index}, {action}"
        );
    }
    assert!(pending.borrow().is_empty());
    assert!(bots.borrow().is_empty());
}

/// tools/evolution_search_oracle.py, check_empty_result. UI tier 0 sends level 3.
/// A literal 0 skips every generation, so a cold Normal worker sends an empty Vec.
#[test]
#[should_panic(expected = "called `Option::unwrap()` on a `None` value")]
fn zero_generation_empty_result_follows_linux_first_unwrap() {
    use gw2_rebuild::graphwar_computer_player_manager::TurnInfo;
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let modules = assemble_remote_modules(queue.clone());
    let mut handler = GraphwarEventHandler::new(queue.clone());
    let bots = ComputerPlayers::new(&mut handler, queue, Rc::downgrade(&modules));
    let mut bots = bots.borrow_mut();
    bots.add_with_name_word(NewBot::from_level(7, 0), 0);
    let turn = TurnInfo { player_id: 7, soldier_id: 101 };
    assert!(bots.start_turn(turn, |sender, params, old, _| {
        assert_eq!(params.level, 0);
        assert!(old.is_empty());
        sender.send(old).unwrap();
        None
    }));
    bots.handle_tick(&GraphwarEvent::Tick(ge::TickEvent { current_tick: 1 }));
}

#[test]
fn idle_bots_follow_all_three_callbacks_in_ten_images() {
    let rows: Vec<Value> = include_str!("../fixtures/bot_callback_scan.jsonl")
        .lines().map(|line| serde_json::from_str(line).unwrap()).collect();
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let mut handler = GraphwarEventHandler::new(queue.clone());
    let bots = ComputerPlayers::new(&mut handler, queue.clone(), Default::default());
    for key in rows[0]["after"].as_array().unwrap() {
        let player_id = key.as_u64().unwrap() as u32;
        bots.borrow_mut().add_computer_player(player_id, 100, 8, 6, 60);
        assert_eq!(params(bots.borrow().get(player_id).unwrap().params), [100, 8, 6, 60]);
        assert_eq!(queue.borrow_mut().drain_entries().len(), 5);
    }
    for row in rows {
        let value = row["value"].as_u64().unwrap() as u32;
        match (row["callback"].as_str().unwrap(), row["tag"].as_u64().unwrap()) {
            // The original tick callback accepts even an unrelated tag when called directly.
            ("tick", 5) => bots.borrow_mut().handle_tick(&GraphwarEvent::NewConnection(ge::NewConnectionEvent {
                connection_id: value,
            })),
            ("tick", 0) => queue.borrow_mut().add_event(GraphwarEvent::Tick(ge::TickEvent {
                current_tick: value,
            })),
            ("turn", 43) => queue.borrow_mut().add_event(GraphwarEvent::TurnInfo(ge::TurnInfoEvent {
                player_id: value, soldier_id: 0,
            })),
            ("remove", 14) => queue.borrow_mut().add_event(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
                entity_id: value,
            })),
            _ => panic!("{row}"),
        }
        handler.process_events();
        let mut remaining: Vec<_> = bots.borrow().iter().map(|(key, _)| key).collect();
        remaining.sort_unstable();
        assert_eq!(json!(remaining), row["after"], "{row}");
        assert_eq!(bots.borrow().ready_count(), remaining.len());
    }
}

#[test]
#[should_panic(expected = "explicit panic")]
fn removal_checks_the_event_before_looking_at_an_empty_table() {
    ComputerPlayers::default().handle_entity_removed_event(&GraphwarEvent::NewConnection(
        ge::NewConnectionEvent { connection_id: 42 },
    ));
}

// The same four event streams run through the original reader in replay_bot_events.py.
#[test]
fn replay_and_live_clients_dispatch_bot_turns_to_their_own_manager() {
    use gw2_rebuild::_scaffold::offline_evolution::WorkerProbe;
    use gw2_rebuild::graphwar_game_client::GraphwarGameClient;

    for (owner, remove, starts) in [(None, false, 0), (Some(8), false, 0),
                                    (Some(7), true, 0), (Some(7), false, 1)] {
        let mut clients = [
            GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None),
            GraphwarGameClient::new(([127, 0, 0, 1], 0).into(), None),
        ];
        let launches = Rc::new(RefCell::new(Vec::new()));
        let _probes: Vec<_> = clients.iter().enumerate().map(|(idx, client)| {
            let log = launches.clone();
            WorkerProbe::attach(&client.get_module::<ComputerPlayers>(), move |job| {
                assert_eq!((job.turn.player_id, job.turn.soldier_id), (7, 101));
                assert_eq!(params(job.params), [55, 40, 5, 15]);
                log.borrow_mut().push(idx);
                None
            })
        }).collect();
        for (idx, client) in clients.iter_mut().enumerate() {
            client.inject_event(GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
                player_id: 7, connection_id: 5,
            }));
            client.inject_event(GraphwarEvent::SkinGraphicsInfo(ge::SkinGraphicsInfoEvent {
                entity_id: 7, graphics_str: "bot_3".into(),
            }));
            if let Some(player_id) = owner {
                client.inject_event(GraphwarEvent::BotAdded(ge::BotAddedEvent {
                    connection_id: 5, player_id, level: 55,
                }));
            }
            if remove {
                client.inject_event(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
                    entity_id: 7,
                }));
            }
            client.inject_event(GraphwarEvent::TurnInfo(ge::TurnInfoEvent {
                player_id: 7, soldier_id: 101,
            }));
            client.process_events();
            assert_eq!(*launches.borrow(), vec![idx; starts]);
            launches.borrow_mut().clear();
        }
    }
}
