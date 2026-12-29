    use super::*;
    use crate::_scaffold::re_meta::graphwar_team_manager::{
        TeamEvent, EVENT_ENTITY_REMOVED, EVENT_REMOVE_TEAM, EVENT_TEAM_INFO, MISSING_TEAM_BYTE,
        SUBSCRIBED_EVENTS, TAG_ENTITY_REMOVED, TAG_REMOVE_TEAM, TAG_TEAM_INFO,
    };

    /// 分队算术 = "#Team2 < #Team1"，平手进 Team1。
    ///
    /// 这条把「两条累加的表达式」与「人数比较的结论」钉在一起：任何一边改了，
    /// 这个穷举会立刻红。
    #[test]
    fn pick_team_is_fewer_players_with_tie_to_team1() {
        for c1 in 0u8..12 {
            for c2 in 0u8..12 {
                let mut bytes = Vec::new();
                bytes.extend(std::iter::repeat(0u8).take(c1 as usize));
                bytes.extend(std::iter::repeat(1u8).take(c2 as usize));
                let got = GraphwarTeamManager::pick_team_from(bytes);
                let want = if c2 < c1 {
                    GraphwarTeam::Team2
                } else {
                    GraphwarTeam::Team1
                };
                assert_eq!(got, want, "c1(Team1)={c1} c2(Team2)={c2}");
            }
        }
    }

    /// 空表 ⇒ Team1；第一个人一定进 Team1。
    #[test]
    fn first_player_joins_team1() {
        let table = GraphwarTeamManager::default();
        assert_eq!(table.get_most_empty_team(), GraphwarTeam::Team1);
        assert_eq!(table.counts(), (0, 0));
    }

    /// 写表 → 广播；删表 → **只有删到了才**广播。
    #[test]
    fn add_and_remove_broadcast_shapes() {
        let mut table = GraphwarTeamManager::default();
        table.add_to_team(7, GraphwarTeam::Team1);
        assert_eq!(
            table.event_queue.borrow_mut().get_event(),
            Some(GraphwarEvent::TeamInfo(ge::TeamInfoEvent {
                entity_id: 7,
                team: GraphwarTeam::Team1,
            }))
        );
        assert_eq!(table.get_team(7), Some(GraphwarTeam::Team1));
        table.remove_from_team(7);
        assert_eq!(
            table.event_queue.borrow_mut().get_event(),
            Some(GraphwarEvent::RemoveTeam(ge::RemoveTeamEvent {
                entity_id: 7
            }))
        );
        assert_eq!(table.get_team(7), None);
        table.remove_from_team(7);
        assert!(table.take_outbox().is_empty());
    }

    /// `entity_removed_event` 就是 `remove_from_team`；查不到时返回 `None` 而非 2。
    #[test]
    fn entity_removed_drops_the_team_row() {
        let mut table = GraphwarTeamManager::default();
        table.add_to_team(3, GraphwarTeam::Team2);
        table.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 3,
        }));
        table.handle_entity_removed_event(&GraphwarEvent::EntityRemoved(ge::EntityRemovedEvent {
            entity_id: 3,
        }));
        assert_eq!(table.take_outbox(), [24, 25]);
        assert_eq!(
            MISSING_TEAM_BYTE, 2,
            "二进制查不到时返回 2（niche），不是第三个队"
        );
        assert_eq!(GraphwarTeam::from_byte(MISSING_TEAM_BYTE), None);
        assert_eq!(GraphwarTeam::from_byte(0), Some(GraphwarTeam::Team1));
        assert_eq!(GraphwarTeam::from_byte(1), Some(GraphwarTeam::Team2));
    }

    /// 一直进人时两队**严格交替**：平手进 Team1，之后永远补人少的那队。
    ///
    /// 这条同时钉住"平手进 Team1"与"少的那队先补"——攻略上就是"第 1、3、5、7 个
    /// 进房的人落在 Team1"。
    #[test]
    fn roster_fills_alternately() {
        let mut table = GraphwarTeamManager::default();
        let mut names = Vec::new();
        for player in 0..8u32 {
            let team = table.get_most_empty_team();
            names.push(if team == GraphwarTeam::Team1 { 1 } else { 2 });
            table.add_to_team(player, team);
        }
        assert_eq!(names, vec![1, 2, 1, 2, 1, 2, 1, 2]);
        assert_eq!(table.counts(), (4, 4));
        assert_eq!(table.len(), 8);
        assert!(!table.is_empty());
    }

    /// 整表重发的条数 = 表长；tag 与载荷长度钉死。
    #[test]
    fn send_all_info_replays_the_whole_table() {
        let mut table = GraphwarTeamManager::default();
        table.add_to_team(1, GraphwarTeam::Team1);
        table.add_to_team(2, GraphwarTeam::Team2);
        table.take_outbox();
        table.send_all_info_events(&GraphwarEvent::NewConnection(ge::NewConnectionEvent {
            connection_id: 1,
        }));
        assert_eq!(table.take_outbox(), [24, 24]);
        assert_eq!(TeamEvent::RemoveTeam { player_id: 0 }.payload_len(), 4);
        assert_eq!(TAG_TEAM_INFO & 0xff, EVENT_TEAM_INFO as u64);
        assert_eq!(TAG_REMOVE_TEAM & 0xff, EVENT_REMOVE_TEAM as u64);
        assert_eq!(TAG_ENTITY_REMOVED & 0xff, EVENT_ENTITY_REMOVED as u64);
    }

    /// `new` 订阅的两条事件，名字与长度都要对得上（长度就是 strlen）。
    #[test]
    fn subscription_names_and_lengths() {
        for (name, len) in SUBSCRIBED_EVENTS {
            assert_eq!(name.len(), len, "{name}");
        }
    }

    // ---- 任务 40：事件流（订阅方向 + 发方向）----

    #[test]
    fn new_registers_the_two_observed_subscriptions() {
        let queue = Rc::default();
        let mut handler = GraphwarEventHandler::new(Rc::clone(&queue));
        let table = GraphwarTeamManager::new(&mut handler, queue, Weak::new());
        for (name, _) in SUBSCRIBED_EVENTS {
            assert_eq!(handler.subscriber_count(name), 1);
        }
        assert!(table.borrow().event_queue.borrow().is_empty());
    }

    #[test]
    fn outbox_tracks_the_two_emitters() {
        let mut table = GraphwarTeamManager::default();
        table.add_to_team(7, GraphwarTeam::Team1);
        table.remove_from_team(7);
        table.remove_from_team(7);
        assert_eq!(table.take_outbox(), [24, 25]);
        assert!(table.event_queue.borrow().is_empty());
    }

    /// `new_connection_event` 的处理 = 整表重播（跳板 `0x3c1fa0` → `0x3c1cf0`）。
    #[test]
    fn new_connection_replays_the_whole_table() {
        let mut table = GraphwarTeamManager::default();
        table.add_to_team(1, GraphwarTeam::Team1);
        table.add_to_team(2, GraphwarTeam::Team2);
        let _ = table.take_outbox();
        table.send_all_info_events(&GraphwarEvent::NewConnection(ge::NewConnectionEvent {
            connection_id: 1,
        }));
        assert_eq!(table.event_queue.borrow().len(), 2);
        assert_eq!(table.take_outbox(), [u16::from(EVENT_TEAM_INFO); 2]);
        // 重播不改表
        assert_eq!(table.get_team(1), Some(GraphwarTeam::Team1));
        assert_eq!(table.counts(), (1, 1));
    }
