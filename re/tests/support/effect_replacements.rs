//! Original downlink controls in effect_replacement_history.py. Check unwind only here.
use gw2_rebuild::graphwar_effect_manager::{EffectType, GraphwarEffectManager};
use gw2_rebuild::graphwar_entity_effect_manager::GraphwarEntityEffectManager;
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_event_queue::GraphwarEventQueue;
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
use gw2_rebuild::graphwar_remote_event_handler::GraphwarRemoteEventHandler;
use std::cell::RefCell;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::rc::Rc;

fn revisions() -> [(GraphwarEvent, GraphwarEvent); 3] {
    let player = |connection_id| {
        GraphwarEvent::PlayerInfo(ge::PlayerInfoEvent {
            player_id: 0x191a_1111,
            connection_id,
        })
    };
    let effect = |pos_x, pos_y, start_tick, effect_type| {
        GraphwarEvent::EffectInfo(ge::EffectInfoEvent {
            effect_id: 0x8271_ac55,
            pos_x,
            pos_y,
            start_tick,
            effect_type,
        })
    };
    let entity = |effect_type| {
        GraphwarEvent::EntityEffectInfo(ge::EntityEffectInfoEvent {
            entity_id: 0xdb75_2811,
            effect_type,
        })
    };
    [
        (player(0x7711_0010), player(0x3df6_2732)),
        (
            effect(0.75, -1.5, 0x7466_1389, EffectType::Death),
            effect(
                -0.0,
                f64::from_bits(0x4038_ff82_fdc8_4013),
                0x6e21_1245,
                EffectType::Spark,
            ),
        ),
        (entity(EffectType::Death), entity(EffectType::Spark)),
    ]
}

fn stored(client: &GraphwarGameClient, event: &GraphwarEvent) {
    match event {
        GraphwarEvent::PlayerInfo(e) => {
            let m = client.get_module::<GraphwarPlayerManager>();
            let m = m.borrow_mut();
            assert_eq!(m.len(), 1);
            assert_eq!(
                m.get_player_connection_id(e.player_id),
                Some(e.connection_id)
            );
        }
        GraphwarEvent::EffectInfo(e) => {
            let m = client.get_module::<GraphwarEffectManager>();
            let m = m.borrow_mut();
            assert_eq!(m.len(), 1);
            let v = m.get_effect(e.effect_id).unwrap();
            assert_eq!(v.pos_x.to_bits(), e.pos_x.to_bits());
            assert_eq!(v.pos_y.to_bits(), e.pos_y.to_bits());
            assert_eq!((v.start_tick, v.effect_type), (e.start_tick, e.effect_type));
        }
        GraphwarEvent::EntityEffectInfo(e) => {
            let m = client.get_module::<GraphwarEntityEffectManager>();
            let m = m.borrow_mut();
            assert_eq!(m.len(), 1);
            assert_eq!(m.get_entity_effect(e.entity_id), Some(e.effect_type));
        }
        _ => unreachable!(),
    }
}

fn take(queue: &mut GraphwarEventQueue, staged: bool, want: Option<&GraphwarEvent>) {
    assert_eq!(queue.len(), usize::from(!staged && want.is_some()));
    assert_eq!(queue.staged_len(), usize::from(staged && want.is_some()));
    queue.send_buffer();
    let got = queue.get_event();
    assert_eq!(got.as_ref(), want);
    if let (Some(GraphwarEvent::EffectInfo(a)), Some(GraphwarEvent::EffectInfo(b))) = (&got, want) {
        assert_eq!(a.pos_x.to_bits(), b.pos_x.to_bits());
        assert_eq!(a.pos_y.to_bits(), b.pos_y.to_bits());
    }
    assert!(queue.is_empty());
}

#[test]
fn repeat_id_mutates_on_the_original_side_of_the_manager_queue_borrow() {
    for staged in [false, true] {
        for busy in [false, true] {
            for (old, new) in revisions() {
                let mut client =
                    GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
                client.event_handler.process_events();
                let owner = &client.event_queue;
                let caller = Rc::new(RefCell::new(GraphwarEventQueue::new()));
                let deliver = |event| {
                    GraphwarRemoteEventHandler::handle_server_remote_event(
                        event,
                        &caller,
                        &Rc::downgrade(&client.modules),
                    )
                };
                deliver(GraphwarEvent::NewConnection(ge::NewConnectionEvent {
                    connection_id: 123,
                }));
                take(
                    &mut caller.borrow_mut(),
                    false,
                    Some(&GraphwarEvent::ConnectedToServer(
                        ge::ConnectedToServerEvent { connection_id: 123 },
                    )),
                );
                take(&mut owner.borrow_mut(), false, None);
                // Keep the dispatcher argument unavailable for both manager operations.
                let mut unused = caller.borrow_mut();
                deliver(old.clone());
                stored(&client, &old);
                take(&mut owner.borrow_mut(), false, Some(&old));

                owner.borrow_mut().set_buffering(staged);
                if busy {
                    let held = owner.borrow_mut();
                    let failure =
                        catch_unwind(AssertUnwindSafe(|| deliver(new.clone()))).unwrap_err();
                    let msg = failure
                        .downcast_ref::<String>()
                        .map(String::as_str)
                        .or_else(|| failure.downcast_ref::<&str>().copied())
                        .unwrap();
                    assert!(msg.contains("already borrowed"), "{msg}");
                    drop(held);
                } else {
                    deliver(new.clone());
                }
                let unchanged = busy && matches!(new, GraphwarEvent::EntityEffectInfo(_));
                stored(&client, if unchanged { &old } else { &new });
                take(&mut owner.borrow_mut(), staged, (!busy).then_some(&new));
                take(&mut unused, false, None);
            }
        }
    }
}
