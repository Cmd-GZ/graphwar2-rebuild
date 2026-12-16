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
        for endpoint in [None, Some((std::net::Ipv6Addr::LOCALHOST, 0).into())] {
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
        let mut server = GameServerData::new(Default::default(), Default::default(), Default::default());
        server.assemble(std::net::TcpListener::bind("127.0.0.1:0").unwrap(), false);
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
