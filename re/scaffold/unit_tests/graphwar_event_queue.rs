    use super::*;
    use crate::graphwar_event::{self as ge, Event};

    impl GraphwarEventQueue {
        pub(crate) fn staged_positions(&self) -> usize {
            self.staged.iter().filter(|entry| entry.event() == Event::PosInfo).count()
        }
    }

    #[test]
    fn queue_layout_and_buffering_flag_match_linux() {
        use std::mem::{offset_of, size_of};

        assert_eq!(size_of::<GraphwarEvent>(), 0x48);
        assert_eq!(size_of::<Option<GraphwarEvent>>(), 0x48);
        assert_eq!(size_of::<GraphwarEventQueue>(), 64);
        assert_eq!(offset_of!(GraphwarEventQueue, queue), 0);
        assert_eq!(offset_of!(GraphwarEventQueue, staged), 0x20);
        assert_eq!(offset_of!(GraphwarEventQueue, buffering), 0x38);
    }

    #[test]
    fn payload_events_round_trip_in_fifo_order() {
        let mut q = GraphwarEventQueue::new();
        q.add_event(GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id: 228 }));
        q.add_event(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 230 }));
        q.add_event(GraphwarEvent::ChatMessage(ge::ChatMessageEvent {
            entity_id: 229,
            message: "glhf".to_string(),
        }));

        assert_eq!(q.len(), 3);
        assert_eq!(
            q.get_event(),
            Some(GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id: 228 }))
        );
        assert_eq!(
            q.drain_entries(),
            vec![
                GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 230 }),
                GraphwarEvent::ChatMessage(ge::ChatMessageEvent {
                    entity_id: 229,
                    message: "glhf".to_string(),
                }),
            ]
        );
        assert!(q.is_empty());
    }

    #[test]
    fn buffering_stages_until_flush_or_clear() {
        let mut q = GraphwarEventQueue::new();
        q.set_buffering(true);
        q.add_event(GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent { entity_id: 9 }));
        assert!(q.is_empty());
        assert_eq!(q.staged_len(), 1);

        q.clear_buffer();
        assert_eq!(q.staged_len(), 0);

        q.add_event(GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id: 12 }));
        q.send_buffer();
        assert_eq!(q.staged_len(), 0);
        assert_eq!(q.len(), 1);
        assert_eq!(
            q.get_event(),
            Some(GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id: 12 }))
        );
    }

    #[test]
    fn c2s_events_keep_tags_and_fields() {
        let mut q = GraphwarEventQueue::new();
        let ev_conn = GraphwarEvent::NewConnection(ge::NewConnectionEvent { connection_id: 11 });
        let ev_drop_reason = GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
            connection_id: 12,
            reason: Some("Incompatible version".to_string()),
        });
        let ev_drop_none = GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent {
            connection_id: 13,
            reason: None,
        });
        let ev_bot = GraphwarEvent::BotAdded(ge::BotAddedEvent {
            connection_id: 11,
            player_id: 201,
            level: 4,
        });

        assert_eq!(ev_conn.event(), Event::NewConnection);
        assert_eq!(ev_conn.wire_tag(), 5);
        assert_eq!(ev_drop_reason.event(), Event::ConnectionRemoved);
        assert_eq!(ev_drop_reason.wire_tag(), 6);
        assert_eq!(ev_drop_none.event(), Event::ConnectionRemoved);
        assert_eq!(ev_bot.event(), Event::BotAdded);
        assert_eq!(ev_bot.wire_tag(), 10);

        q.add_event(ev_conn.clone());
        q.add_event(ev_drop_reason.clone());
        q.add_event(ev_drop_none.clone());
        q.add_event(ev_bot.clone());
        assert_eq!(q.len(), 4);
        assert_eq!(
            q.drain_entries(),
            vec![ev_conn.clone(), ev_drop_reason.clone(), ev_drop_none.clone(), ev_bot.clone()]
        );

        q.add_event(ev_conn);
        q.add_event(ev_drop_none);
        q.add_event(ev_bot);
        assert_eq!(
            q.drain_tags(),
            vec![Event::NewConnection, Event::ConnectionRemoved, Event::BotAdded]
        );
        assert!(q.is_empty());
    }
