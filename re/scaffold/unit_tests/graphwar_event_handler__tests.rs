    use super::*;
    use std::mem::{offset_of, size_of};

    #[test]
    fn handler_and_subscription_bucket_layout() {
        assert_eq!(size_of::<GraphwarEventHandler>(), 56);
        assert_eq!(offset_of!(GraphwarEventHandler, queue), 0);
        assert_eq!(offset_of!(GraphwarEventHandler, subscribers), 8);
        assert_eq!(size_of::<Discriminant<GraphwarEvent>>(), 8);
        assert_eq!(size_of::<(Discriminant<GraphwarEvent>, Subscribers)>(), 56);
        assert_eq!(size_of::<(u32, Callback)>(), 24);
    }

    #[test]
    fn client_subscriptions_follow_the_linux_construction_order() {
        // The installed vtables in fixtures/manager_callbacks.tsv have size 8.
        // Check the environments stored in the event handler, including live TCP.
        let mut expected = Vec::new();
        for line in include_str!("../../fixtures/game_client_truth.jsonl").lines() {
            let slot: serde_json::Value = serde_json::from_str(line).unwrap();
            if slot["op"] != "add" {
                break;
            }
            for sub in slot["subs"].as_array().unwrap() {
                let event = Event::from_dispatch_name(sub[1].as_str().unwrap()).unwrap();
                assert_eq!(event.wire_tag(), sub[0]);
                expected.push((subscription_key(sub[1].as_str().unwrap()).unwrap(), 8));
            }
        }
        assert_eq!(expected.len(), 69);
        for endpoint in [
            (std::net::Ipv6Addr::LOCALHOST, 0).into(),
            (std::net::Ipv4Addr::LOCALHOST, 35245).into(),
        ] {
            let client = crate::graphwar_game_client::GraphwarGameClient::new(endpoint, None);
            let mut actual: Vec<_> = client.event_handler.subscribers.iter()
                .flat_map(|(&tag, bucket)| bucket.iter().map(move |(&id, cb)| {
                    (id, (tag, std::mem::size_of_val(&**cb)))
                }))
                .collect();
            // Other clients can subscribe concurrently. Only compare relative order.
            actual.sort_unstable_by_key(|&(id, _)| id);
            let actual: Vec<_> = actual.into_iter().map(|(_, pair)| pair).collect();
            assert_eq!(actual, expected, "{endpoint:?}");
        }
    }

    #[test]
    fn server_connection_slots_capture_one_weak_each() {
        use crate::graphwar_game_server::GameServerData;
        let mut server = GameServerData::new(Default::default(), Default::default());
        server.assemble(|| std::net::TcpListener::bind("127.0.0.1:0"), false).unwrap();
        let mut entries: Vec<_> = server.event_handler.subscribers.iter()
            .flat_map(|(&tag, bucket)| bucket.iter().map(move |(&id, cb)| {
                (id, (tag, std::mem::size_of_val(&**cb)))
            }))
            .collect();
        entries.sort_unstable_by_key(|&(id, _)| id);
        let layout: Vec<_> = entries.into_iter().map(|(_, slot)| slot).collect();
        let expected: Vec<_> = include_str!("../../fixtures/server_connection_truth.jsonl")
            .lines().take(20).flat_map(|line| {
                let manager: serde_json::Value = serde_json::from_str(line).unwrap();
                manager["subs"].as_array().unwrap().iter()
                    .map(|s| {
                        let name = s[1].as_str().unwrap();
                        assert_eq!(Event::from_dispatch_name(name).unwrap().wire_tag(), s[0]);
                        (subscription_key(name).unwrap(), 8)
                    }).collect::<Vec<_>>()
            }).collect();
        assert_eq!(layout.len(), 88);
        assert_eq!(expected.len(), 79);
        assert_eq!(layout[..79], expected);
    }

    #[test]
    fn callback_can_append_behind_pending_events_in_the_same_pump() {
        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut handler = GraphwarEventHandler::new(Rc::clone(&queue));
        let logs = [Rc::new(RefCell::new(Vec::new())), Rc::new(RefCell::new(Vec::new()))];
        for (index, log) in logs.iter().enumerate() {
            let log = Rc::clone(log);
            let queue = Rc::clone(&queue);
            handler.subscribe_to_event("tick_event", Box::new(move |entry| {
                let GraphwarEvent::Tick(ge::TickEvent { current_tick }) = *entry else {
                    panic!("wrong tag");
                };
                log.borrow_mut().push(current_tick);
                if index == 0 && current_tick == 1 {
                    queue.borrow_mut().add_event(GraphwarEvent::Tick(ge::TickEvent { current_tick: 3 }));
                }
            }));
        }
        for current_tick in [1, 2] {
            queue.borrow_mut().add_event(GraphwarEvent::Tick(ge::TickEvent { current_tick }));
        }
        queue.borrow_mut().add_event(GraphwarEvent::Tick(ge::TickEvent { current_tick: 4 }));
        queue.borrow_mut().add_event(GraphwarEvent::TickRequest(ge::TickRequestEvent {}));
        assert_eq!(handler.process_observed(), [Event::TickEvent; 4]);
        for log in logs {
            assert_eq!(*log.borrow(), [1, 2, 4, 3]);
        }
        assert!(queue.borrow().is_empty());
    }

    #[test]
    fn replay_observes_after_each_dispatch_and_after_empty_pumps() {
        use crate::_scaffold::replay::probe::{Observer, Subscription};
        use crate::graphwar_game_client::GraphwarGameClient;
        use crate::graphwar_game_recorder::EventInfo;
        use crate::graphwar_module_container::GraphwarModuleContainer;

        #[derive(Debug, PartialEq)]
        enum Step {
            Callback,
            Seen(Event),
            Done,
        }

        struct Trace(Rc<RefCell<Vec<Step>>>);

        impl Observer for Trace {
            fn delivery(&self, _: &EventInfo) {}
            fn step(&self) {}

            fn dispatched(&self, modules: &RefCell<GraphwarModuleContainer>, event: &GraphwarEvent) {
                assert!(modules.try_borrow_mut().is_ok());
                self.0.borrow_mut().push(Step::Seen(event.event()));
            }

            fn pumped(&self, client: &GraphwarGameClient) {
                assert!(client.event_queue.borrow().is_empty());
                self.0.borrow_mut().push(Step::Done);
            }
        }

        let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
        let mut client = GraphwarGameClient {
            event_handler: GraphwarEventHandler::new(queue.clone()),
            event_queue: queue.clone(),
            modules: Rc::default(),
        };
        let steps = Rc::new(RefCell::new(Vec::new()));
        let trace = steps.clone();
        let pending = queue.clone();
        client.subscribe_to_event("tick_request_event", Box::new(move |_| {
            trace.borrow_mut().push(Step::Callback);
            pending.borrow_mut().add_event(GraphwarEvent::GameHeartbeat(ge::GameHeartbeatEvent {}));
        }));
        let watch = Subscription::new(&client, Trace(steps.clone()));
        let counts = client.event_handler.subscribers();
        let enqueue = || queue.borrow_mut().add_event(GraphwarEvent::TickRequest(ge::TickRequestEvent {}));

        enqueue();
        client.process_events();
        client.process_events();
        assert_eq!(client.event_handler.subscribers(), counts);
        assert_eq!(*steps.borrow(), [
            Step::Callback, Step::Seen(Event::TickRequest), Step::Seen(Event::GameHeartbeat),
            Step::Done, Step::Done,
        ]);

        steps.borrow_mut().clear();
        enqueue();
        client.event_handler.process_events();
        drop(watch);
        enqueue();
        client.process_events();
        assert_eq!(*steps.borrow(), [Step::Callback, Step::Callback]);
        assert!(queue.borrow().is_empty());
    }

    #[path = "../../tests/support/random_state.rs"]
    mod random_state;

    #[test]
    fn game_server_data_new_constructs_event_handler_before_module_container() {
        use crate::graphwar_game_info::GameInfo;
        use crate::graphwar_game_server::GameServerData;
        use std::sync::{Arc, Mutex};
        use random_state::ThreadHashProbe;

        std::thread::spawn(|| {
            let probe = ThreadHashProbe::calibrate();
            let k0_before = probe.next_k0();

            let mut data = GameServerData::new(
                Arc::new(Mutex::new(false)),
                Arc::new(Mutex::new(GameInfo::default())),
            );
            let k0_after_new = probe.next_k0();
            assert_eq!(
                k0_after_new.wrapping_sub(k0_before).wrapping_sub(1),
                2,
                "GameServerData::new must construct exactly 2 HashMaps"
            );

            let eh_k0 = probe.ordinal(data.event_handler.subscribers.hasher());
            let mc_k0 = probe.ordinal(data.modules.borrow().test_hasher());
            assert_eq!(
                eh_k0.wrapping_sub(k0_before),
                1,
                "ordinal 0 must be GraphwarEventHandler::new"
            );
            assert_eq!(
                mc_k0.wrapping_sub(k0_before),
                2,
                "ordinal 1 must be GraphwarModuleContainer::new"
            );

            let listener = std::net::TcpListener::bind("127.0.0.1:0").expect("bind loopback");
            data.assemble(|| Ok(listener), false).unwrap();
            let k0_after_assemble = probe.next_k0();
            // `server_p1` ordinals 2..=114 = 113 HashMaps/HashSets constructed inside `assemble`
            // (25 manager containers + 88 event subscription maps, including duplicate subscriptions).
            let assemble_maps = k0_after_assemble.wrapping_sub(k0_after_new).wrapping_sub(1);
            assert_eq!(
                assemble_maps, 113,
                "GameServerData::assemble must construct 113 maps (25 manager maps + 88 subscriptions)"
            );
        })
        .join()
        .expect("server startup order test thread panicked");
    }

    #[path = "live_room_publication.rs"]
    mod live_room_publication;

    fn set_publication_order(server: &mut crate::graphwar_game_server::GameServerData, publish_first: bool) {
        // Replay both relative orders without adding a subscriber or depending on
        // the process's RandomState. The other callbacks keep their own slots.
        let tag = subscription_key("entity_removed_event").unwrap();
        let callbacks = server.event_handler.subscribers.get_mut(&tag).unwrap();
        let slots: Vec<_> = callbacks.keys().copied().filter(|&id| id == 46 || id == 87).collect();
        assert_eq!(slots.len(), 2);
        if (slots[0] == 87) != publish_first {
            let [Some(a), Some(b)] = callbacks.get_disjoint_mut([&46, &87]) else {
                unreachable!()
            };
            std::mem::swap(a, b);
        }
    }

    #[test]
    fn final_room_count_depends_on_the_last_entity_notification() {
        use crate::_scaffold::id_probe::IdProbe;
        use crate::graphwar_game_server::GameServerData;
        use crate::graphwar_game_state_manager::GraphwarGameStateManager as State;
        use crate::graphwar_id_maker::GraphwarIdMaker;
        use crate::graphwar_player_manager::GraphwarPlayerManager as Players;
        use crate::graphwar_soldier_manager::GraphwarSoldierManager as Soldiers;

        #[derive(serde::Deserialize)]
        struct Sample {
            remaining: usize,
            player: u32,
            callbacks: Vec<(String, Option<u32>, u32)>,
            advertised: u32,
        }

        let mut cases = std::collections::BTreeSet::new();
        for line in include_str!("../../fixtures/server_final_publication.jsonl").lines() {
            let sample: Sample = serde_json::from_str(line).unwrap();
            let publish_first = sample.callbacks[1].0 == "publish";
            assert!(cases.insert((sample.remaining, publish_first)));
            let ids = IdProbe::install(1);
            let mut server = GameServerData::new(Default::default(), Default::default());
            server.assemble(|| std::net::TcpListener::bind("127.0.0.1:0"), false).unwrap();
            assert_eq!(ids.cursor(), 89);
            let state = server.modules.borrow().get_module::<State>().unwrap();
            let players = server.modules.borrow().get_module::<Players>().unwrap();
            let soldiers = server.modules.borrow().get_module::<Soldiers>().unwrap();
            let connection = GraphwarIdMaker::get_unique_id();
            let player = state.borrow_mut().request_new_player(connection).unwrap();
            assert_eq!(player, sample.player);
            for _ in 0..2 {
                state.borrow_mut().request_add_soldier(player);
            }
            server.event_handler.process_events();
            for _ in sample.remaining..2 {
                state.borrow_mut().request_remove_soldier(player);
                server.event_handler.process_events();
            }
            assert_eq!(soldiers.borrow().get_soldiers_from_owner(player).len(), sample.remaining);
            assert_eq!(server.room_info.lock().unwrap().current_player_count, 1);

            set_publication_order(&mut server, publish_first);
            *server.state.lock().unwrap() = false;
            state.borrow_mut().set_name("A".into());
            state.borrow_mut().remove_all_players();
            server.event_handler.process_events();
            assert!(players.borrow().is_empty());
            assert!(soldiers.borrow().get_soldiers_from_owner(player).is_empty());
            assert!(*server.state.lock().unwrap());
            let room = server.room_info.lock().unwrap();
            assert_eq!(room.room_name, "A");
            assert_eq!(room.current_player_count, sample.advertised);
        }
        assert_eq!(cases.len(), 6);
    }
