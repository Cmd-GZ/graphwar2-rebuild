//! Structural checks. The original callback and gzip results live in
//! game_recorder_truth.rs, obtained independently from the supplied ELF.

use gw2_rebuild::_scaffold::events;
use gw2_rebuild::_scaffold::re_meta::graphwar_game_recorder::{STATE_ENDING_GAME, STATE_SETUP};
use gw2_rebuild::_scaffold::replay_store::replay_path;

use gw2_rebuild::_scaffold::turnstate;
use gw2_rebuild::graphwar_event_handler;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_game_recorder;
use gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler;
use std::cell::RefCell;
use std::rc::Rc;

use events::Event;
use graphwar_game_recorder::*;
use turnstate::GameState;

#[test]
fn subscribes_to_32_info_events_only() {
    assert_eq!(SUBSCRIPTIONS.len(), 32);
    // 24 条 `*_info_event` + 8 条同样单向广播但不带 `_info` 的
    let non_info = [
        "entity_removed_event",
        "remove_team_event",
        "function_fire_event",
        "function_active_event",
        "function_points_event",
        "clear_obstacles_event",
        "add_obstacle_event",
        "destroy_obstacle_event",
    ];
    let mut n_info = 0;
    for s in SUBSCRIPTIONS {
        assert!(!s.contains("_request_event"), "{} 是请求事件，不该订", s);
        if s.ends_with("_info_event") {
            n_info += 1;
        } else {
            assert!(non_info.contains(&s), "{} 既不是 info 也不在白名单里", s);
        }
    }
    assert_eq!(n_info, 24);
    assert_eq!(n_info + non_info.len(), 32);
    // 每条都必须在派发表里（否则订阅名就是编的）。
    for s in SUBSCRIPTIONS {
        assert!(
            Event::from_dispatch_name(s).is_some(),
            "{} 不在 events.rs 的派发表里",
            s
        );
    }
    // 录像必须含状态机事件，否则「何时落盘」无从判断。
    assert!(SUBSCRIPTIONS.contains(&"game_state_info_event"));
    // 32 条互不重复。
    let mut v = SUBSCRIPTIONS.to_vec();
    let n = v.len();
    v.sort_unstable();
    v.dedup();
    assert_eq!(v.len(), n);
}

#[test]
fn ending_game_is_six_and_setup_is_one() {
    assert_eq!(STATE_ENDING_GAME, 6);
    assert_eq!(STATE_SETUP, 1);
    assert_eq!(GameState::EndingGame as u8, STATE_ENDING_GAME);
    assert_eq!(GameState::Setup as u8, STATE_SETUP);
}

fn state(game_state: GameState) -> GraphwarEvent {
    GraphwarEvent::GameStateInfo(gw2_rebuild::graphwar_event::GameStateInfoEvent { game_state })
}

fn client_with_recorder() -> (GraphwarGameClient, Rc<RefCell<GraphwarGameRecorder>>) {
    let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    // Isolate later transitions from the Connecting event queued at construction.
    client.event_handler.process_events();
    client.start_game_recorder();
    let recorder = client.get_module::<GraphwarGameRecorder>();
    assert!(Rc::ptr_eq(
        &recorder.borrow().module_container().upgrade().unwrap(),
        &client.modules,
    ));
    (client, recorder)
}

fn dispatch(client: &mut GraphwarGameClient, tick: u32, event: GraphwarEvent) {
    client
        .get_module::<GraphwarTickHandler>()
        .borrow_mut()
        .current_tick = tick;
    client.event_queue.borrow_mut().add_event(event);
    client.event_handler.process_events();
}

#[test]
fn queued_before_subscription_is_recorded_at_dispatch() {
    let mut client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
    client.start_game_recorder();
    let recorder = client.get_module::<GraphwarGameRecorder>();
    assert!(recorder.borrow().is_empty());
    dispatch(&mut client, 9, state(GameState::Setup));
    let expected = [
        EventInfo {
            tick: 9,
            event: state(GameState::Connecting),
        },
        EventInfo {
            tick: 9,
            event: state(GameState::Setup),
        },
    ];
    assert_eq!(recorder.borrow().events(), &expected);
    let weak = recorder.borrow().self_weak().clone();
    drop(client);
    assert!(recorder.borrow().module_container().upgrade().is_none());
    drop(recorder);
    assert!(weak.upgrade().is_none());
}

#[test]
fn save_on_ending_game_rising_edge() {
    let (mut client, r) = client_with_recorder();
    dispatch(&mut client, 100, state(GameState::ExecutingResults));
    assert_eq!(r.borrow().len(), 1);
    dispatch(&mut client, 110, state(GameState::EndingGame));
    assert_eq!(r.borrow().last_state(), STATE_ENDING_GAME);
    assert!(r.borrow().is_empty());
    dispatch(&mut client, 111, state(GameState::EndingGame));
    assert_eq!(r.borrow().len(), 1);
    assert_eq!(r.borrow().events()[0].tick, 111);
    dispatch(&mut client, 112, state(GameState::ExecutingResults));
    dispatch(&mut client, 113, state(GameState::EndingGame));
    assert!(r.borrow().is_empty());
}

#[test]
fn setup_after_ending_clears_the_buffer() {
    let (mut client, r) = client_with_recorder();
    dispatch(&mut client, 1, state(GameState::Setup));
    dispatch(&mut client, 2, state(GameState::EndingGame));
    assert!(r.borrow().is_empty());
    dispatch(
        &mut client,
        3,
        GraphwarEvent::GameStartRequest(gw2_rebuild::graphwar_event::GameStartRequestEvent {}),
    );
    // Requests are forwarded but do not belong in a replay.
    assert!(r.borrow().is_empty());
    assert_eq!(r.borrow().last_state(), STATE_ENDING_GAME);
    dispatch(
        &mut client,
        3,
        GraphwarEvent::TurnInfo(gw2_rebuild::graphwar_event::TurnInfoEvent {
            player_id: 1,
            soldier_id: 7,
        }),
    );
    assert_eq!(r.borrow().len(), 1);
    assert_eq!(r.borrow().events()[0].tick, 3);
    assert_eq!(r.borrow().last_state(), STATE_ENDING_GAME);
    dispatch(&mut client, 4, state(GameState::Setup));
    assert_eq!(r.borrow().last_state(), STATE_SETUP);
    assert!(r.borrow().is_empty());
    dispatch(&mut client, 5, state(GameState::Setup));
    assert_eq!(r.borrow().len(), 1);
}

#[test]
fn path_is_dir_plus_unix_seconds() {
    assert_eq!(replay_path(0), "user://replays/0");
    assert_eq!(replay_path(1782642754), "user://replays/1782642754");
    assert_eq!(replay_path(u64::MAX), "user://replays/18446744073709551615");
}

#[test]
fn one_line_json_has_event_before_tick() {
    let (mut client, r) = client_with_recorder();
    dispatch(
        &mut client,
        9,
        GraphwarEvent::TurnInfo(gw2_rebuild::graphwar_event::TurnInfoEvent {
            player_id: 1,
            soldier_id: 7,
        }),
    );
    dispatch(&mut client, 10, state(GameState::Setup));
    assert_eq!(
        r.borrow().save_game_text(),
        concat!(
            r#"{"event":{"TurnInfo":{"player_id":1,"soldier_id":7}},"tick":9}"#,
            "\n",
            r#"{"event":{"GameStateInfo":{"game_state":"Setup"}},"tick":10}"#,
            "\n",
        )
    );
    let empty = EventInfo {
        event: GraphwarEvent::GameStartRequest(
            gw2_rebuild::graphwar_event::GameStartRequestEvent {},
        ),
        tick: u32::MAX,
    };
    assert_eq!(
        empty.to_json_line(),
        r#"{"event":{"GameStartRequest":{}},"tick":4294967295}"#
    );
}

#[test]
fn event_info_is_80_bytes() {
    assert_eq!(std::mem::size_of::<GraphwarEvent>(), 72);
    assert_eq!(std::mem::offset_of!(EventInfo, tick), 72);
    assert_eq!(std::mem::size_of::<EventInfo>(), 80);
}

/// `new`（arm64 `0x3d7e3c` / x86 `0x3d5260`）的**三条接线**：自指 Weak、队列 Rc、容器 Weak，
/// 外加 32 条订阅真的落到一个**真 handler** 上（不是我们自报的 `subscribed` 字段 ——
/// 那个字段原版没有，本轮已删）。
#[test]
fn new_subscribes_all_32_into_a_real_handler() {
    use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
    use std::rc::Weak;

    let mut handler = graphwar_event_handler::GraphwarEventHandler::default();
    let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
    let rec = GraphwarGameRecorder::new(&mut handler, queue.clone(), Weak::new());

    for name in SUBSCRIPTIONS {
        assert_eq!(handler.subscriber_count(name), 1, "{name} 没订上");
    }
    assert_eq!(handler.subscribers().len(), SUBSCRIPTIONS.len());
    // 队列是同一个 Rc（原版 `[+0x38] = 实参1`）
    assert!(Rc::ptr_eq(rec.borrow().event_queue(), &queue));
    // 自指 Weak（原版 `[+0x30] = 自身 RcInner`）
    assert!(Rc::ptr_eq(
        &rec.borrow().self_weak().upgrade().unwrap(),
        &rec
    ));
    assert!(rec.borrow().module_container().upgrade().is_none());
    let weak = rec.borrow().self_weak().clone();
    drop(rec);
    assert!(weak.upgrade().is_none());
}
