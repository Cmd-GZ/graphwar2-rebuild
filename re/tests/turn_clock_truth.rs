//! Compare the shared timer words and published events at the same boundaries
//! exercised by turn_timer_edges.py on the Linux release.

use gw2_rebuild::{
    graphwar_event::GameStateInfoEvent,
    graphwar_event::{EndOfTurnInfoEvent, GraphwarEvent, TimeModeInfoEvent, TurnModeInfoEvent},
    graphwar_game_client::GraphwarGameClient,
    graphwar_game_state_manager::GraphwarGameState,
    graphwar_mode_manager::{GraphwarModeManager, TimeMode},
    graphwar_tick_handler::GraphwarTickHandler,
    graphwar_turn_manager::{GraphwarTurnManager, TurnMode},
};
use std::net::Ipv6Addr;

const TIMERS: [(TimeMode, Option<u32>); 6] = [
    (TimeMode::Timer30s, Some(1800)),
    (TimeMode::Timer1m, Some(3600)),
    (TimeMode::Timer2m, Some(7200)),
    (TimeMode::Timer3m, Some(10800)),
    (TimeMode::Timer5m, Some(18000)),
    (TimeMode::TimerInf, None),
];

fn deadline(time_mode: TimeMode, end_of_turn_tick: u32) -> GraphwarEvent {
    GraphwarEvent::EndOfTurnInfo(EndOfTurnInfoEvent {
        end_of_turn_tick,
        time_mode,
    })
}

fn expect_only(client: &GraphwarGameClient, event: GraphwarEvent) {
    let mut queue = client.event_queue.borrow_mut();
    assert_eq!(queue.get_event(), Some(event));
    assert!(queue.is_empty());
}

fn client_in_mode(turn_mode: TurnMode) -> GraphwarGameClient {
    let client = GraphwarGameClient::new((Ipv6Addr::LOCALHOST, 0).into(), None);
    expect_only(
        &client,
        GraphwarEvent::GameStateInfo(GameStateInfoEvent {
            game_state: GraphwarGameState::Connecting,
        }),
    );
    let mode = GraphwarEvent::TurnModeInfo(TurnModeInfoEvent { turn_mode });
    deliver(&client, mode.clone());
    expect_only(&client, mode);
    client
}

fn deliver(client: &GraphwarGameClient, event: GraphwarEvent) {
    let bytes = event.serialize().unwrap();
    client.inject_event(GraphwarEvent::deserialize(&bytes).unwrap());
}

#[test]
fn inbound_deadlines_keep_the_received_word_and_republish_the_timer_class() {
    for turn_mode in [TurnMode::SequentialTurns, TurnMode::SimultaneousTurns] {
        let client = client_in_mode(turn_mode);
        let turns = client.get_module::<GraphwarTurnManager>();
        let modes = client.get_module::<GraphwarModeManager>();
        for tick in [0, 1, u32::MAX] {
            for (timer, duration) in TIMERS {
                let selected = modes.borrow().time_mode;
                deliver(&client, deadline(timer, tick));
                let flag = u32::from(duration.is_some());
                let actual = turns.borrow().get_end_of_turn_tick();
                #[cfg(not(feature = "player-build"))]
                assert_eq!(actual.words(), (flag, tick));
                #[cfg(feature = "player-build")]
                assert_eq!(actual, (flag == 1).then_some(tick));
                assert_eq!(modes.borrow().time_mode, selected);
                let event = if duration.is_some() {
                    deadline(TimeMode::Timer1m, tick)
                } else {
                    deadline(TimeMode::TimerInf, 0)
                };
                expect_only(&client, event);
            }
        }
    }
}

#[test]
fn rotation_clears_only_the_flag_and_wraps_finite_deadlines() {
    let mut modes = vec![5];
    for a in 0..6 {
        for b in 0..6 {
            modes.extend([a, b]);
        }
    }
    let mut rotations: Vec<_> = modes
        .iter()
        .enumerate()
        .map(|(offset, &kind)| ((1_u32 << 31) - 36 + offset as u32, kind))
        .collect();
    for (kind, (_, duration)) in TIMERS.iter().enumerate().take(5) {
        let last = u32::MAX - duration.unwrap();
        for now in [0, 57, u32::MAX, last, last + 1, last + 2] {
            rotations.extend([(now, kind), (now, 5)]);
        }
    }
    assert_eq!(rotations.len(), 133);
    for turn_mode in [TurnMode::SequentialTurns, TurnMode::SimultaneousTurns] {
        let client = client_in_mode(turn_mode);
        let clock = client.get_module::<GraphwarTickHandler>();
        let turns = client.get_module::<GraphwarTurnManager>();

        // Seed the inactive word explicitly. Its initial value is unspecified.
        let mut stored = 0xc0ffee;
        deliver(&client, deadline(TimeMode::TimerInf, stored));
        expect_only(&client, deadline(TimeMode::TimerInf, 0));
        for &(now, kind) in &rotations {
            let (time_mode, duration) = TIMERS[kind];
            clock.borrow_mut().current_tick = now;
            let change = GraphwarEvent::TimeModeInfo(TimeModeInfoEvent { time_mode });
            deliver(&client, change.clone());
            expect_only(&client, change);
            turns.borrow_mut().next_turn();
            if let Some(duration) = duration {
                stored = now.wrapping_add(duration);
            }
            let flag = u32::from(duration.is_some());
            let actual = turns.borrow().get_end_of_turn_tick();
            #[cfg(not(feature = "player-build"))]
            assert_eq!(actual.words(), (flag, stored));
            #[cfg(feature = "player-build")]
            assert_eq!(actual, (flag == 1).then_some(stored));
            let published = if duration.is_some() { stored } else { 0 };
            expect_only(&client, deadline(time_mode, published));
        }
    }
}
