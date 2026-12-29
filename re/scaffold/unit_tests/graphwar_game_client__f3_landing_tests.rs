    use super::*;
    use crate::_scaffold::live_runtime::{add_nanos, nanos_between};
    use crate::_scaffold::re_meta::graphwar_game_client::{
        add_bot_value, EVENT_TAG_BASE, REQUEST_CONSTRUCTORS,
    };
    use crate::_scaffold::replay::player_truth::with_samples;

    #[test]
    fn setup_requests_use_the_shared_queue_and_preserve_player_bits() {
        use GraphwarEvent::*;
        let mut client = after_initial_state();
        let player_id = 0xfedcba98;
        client.request_change_team(player_id);
        client.request_remove_player(player_id);
        client.request_add_soldier(player_id);
        client.request_remove_soldier(player_id);
        client.request_axis_mode_change();
        client.request_function_mode_change();
        client.request_turn_mode_change();
        client.request_time_mode_change();
        let mut queue = client.event_queue.borrow_mut();
        for (index, event) in [
            ChangeTeamRequest(ge::ChangeTeamRequestEvent { player_id }),
            RemovePlayerRequest(ge::RemovePlayerRequestEvent { player_id }),
            AddSoldierRequest(ge::AddSoldierRequestEvent { player_id }),
            RemoveSoldierRequest(ge::RemoveSoldierRequestEvent { player_id }),
            AxisModeChangeRequest(ge::AxisModeChangeRequestEvent {}),
            FunctionModeChangeRequest(ge::FunctionModeChangeRequestEvent {}),
            TurnModeChangeRequest(ge::TurnModeChangeRequestEvent {}),
            TimeModeChangeRequest(ge::TimeModeChangeRequestEvent {}),
        ]
        .into_iter()
        .enumerate()
        {
            assert_eq!(
                event.wire_tag(),
                REQUEST_CONSTRUCTORS[index].kind.event().wire_tag()
            );
            assert_eq!(queue.get_event(), Some(event));
        }
        assert!(queue.is_empty());
    }

    // -- 12.2 两条 get_module 单态化 -----------------------------------------

    #[test]
    fn client_get_returns_the_registered_module_and_releases_its_borrow() {
        let client = after_initial_state();
        let recorder = Rc::new(RefCell::new(GraphwarGameRecorder::detached()));
        client.modules.borrow_mut().add_module(recorder.clone());
        let clock = client.modules.borrow().get_module::<GraphwarTickHandler>().unwrap();
        let counts = (Rc::strong_count(&recorder), Rc::strong_count(&clock));
        {
            let _guard = client.modules.borrow();
            let time = client.get_module::<GraphwarTickHandler>();
            let saved = client.get_module::<GraphwarGameRecorder>();
            assert!(Rc::ptr_eq(&saved, &recorder) && Rc::ptr_eq(&time, &clock));
            assert_eq!(Rc::strong_count(&saved), counts.0 + 1);
            assert_eq!(Rc::strong_count(&time), counts.1 + 1);
            drop(_guard);
            assert!(client.modules.try_borrow_mut().is_ok());
        }
        assert_eq!(counts, (Rc::strong_count(&recorder), Rc::strong_count(&clock)));
    }

    #[test]
    #[should_panic(expected = "None")]
    fn missing_module_panics_like_the_original_unwrap() {
        after_initial_state().get_module::<GraphwarGameRecorder>();
    }

    #[test]
    fn bot_request_uses_the_connection_handler_even_when_local_ids_disagree() {
        let mut client = after_initial_state();
        let handler = client.get_module::<GraphwarClientConnectionHandler<std::net::TcpStream>>();
        let local = client.get_module::<GraphwarLocalPlayerManager>();
        for line in include_str!("../../fixtures/add_bot_requests.jsonl").lines() {
            let row: serde_json::Value = serde_json::from_str(line).unwrap();
            let level = row["level"].as_u64().unwrap() as u32;
            if let Some(index) = row["index"].as_u64() {
                assert_eq!(add_bot_value(&format!("add_bot_{index}")), Some(level));
            }
            handler.borrow_mut().connection_id = row["connected"].as_bool().unwrap()
                .then_some(row["connection_id"].as_u64().unwrap() as u32);
            local.borrow_mut().connection_id = row["local"].as_bool().unwrap()
                .then_some(row["local_id"].as_u64().unwrap() as u32);
            client
                .event_queue
                .borrow_mut()
                .add_event(GraphwarEvent::GameStartRequest(
                    ge::GameStartRequestEvent {},
                ));
            client.request_add_bot(level);
            let mut queue = client.event_queue.borrow_mut();
            assert_eq!(
                queue.get_event(),
                Some(GraphwarEvent::GameStartRequest(
                    ge::GameStartRequestEvent {}
                ))
            );
            if !row["record"].is_null() {
                let event = queue.get_event().unwrap();
                let GraphwarEvent::NewBotRequest(ge::NewBotRequestEvent {
                    connection_id,
                    level,
                }) = event
                else {
                    panic!("unexpected request: {event:?}");
                };
                let mut record = (EVENT_TAG_BASE | u64::from(event.wire_tag())).to_le_bytes().to_vec();
                record.extend(connection_id.to_le_bytes());
                record.extend(level.to_le_bytes());
                let hex: String = record.iter().map(|v| format!("{v:02x}")).collect();
                assert_eq!(hex, row["record"]);
                let wire = event.serialize().unwrap();
                assert_eq!(wire, row["wire"].as_str().unwrap().as_bytes());
            }
            assert!(queue.is_empty());
            assert_eq!(queue.staged_len(), 0);
        }
    }

    fn after_initial_state() -> GraphwarGameClient {
        let client = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        let initial = client.event_queue.borrow_mut().get_event().unwrap();
        assert_eq!(initial.wire_tag(), 30);
        assert!(client.event_queue.borrow().is_empty());
        client
    }

    // -- 12.3 request_game_name_change --------------------------------------

    /// tag 22 + 载荷是那个串本身（`0x51763e` 的立即数 / `0x517621` 的 memcpy）。
    #[test]
    fn game_name_request_carries_the_name_and_tag_22() {
        let mut client = after_initial_state();
        client.request_game_name_change("US Room 1");
        let item = client.event_queue.borrow_mut().get_event().unwrap();
        assert_eq!(item.wire_tag(), 22);
        assert_eq!(item, GraphwarEvent::GameNameRequest(ge::GameNameRequestEvent {
            game_name: "US Room 1".to_owned(),
        }));
        assert!(client.event_queue.borrow().is_empty());
    }

    #[test]
    fn lock_request_negates_the_flag_and_uses_tag_68() {
        use crate::graphwar_game_state_manager::GraphwarGameStateManager;
        let mut client = after_initial_state();
        let state = client.modules.borrow().get_module::<GraphwarGameStateManager>().unwrap();
        for flag in [false, true] {
            state.borrow_mut().lock = flag;
            client.request_lock_change();
            let item = client.event_queue.borrow_mut().get_event().unwrap();
            assert_eq!(item.wire_tag(), 68);
            assert_eq!(item, GraphwarEvent::LockRequest(ge::LockRequestEvent { lock: !flag }));
            assert_eq!(state.borrow().lock, flag);
        }
        assert!(client.event_queue.borrow().is_empty());
    }

    #[test]
    fn chat_message_sends_one_event_with_local_entity_id() {
        let mut client = after_initial_state();
        let handler = client.modules.borrow()
            .get_module::<GraphwarClientConnectionHandler<std::net::TcpStream>>().unwrap();
        handler.borrow_mut().connection_id = Some(232);
        client.send_chat_message("hi".into());
        let item = client.event_queue.borrow_mut().get_event().unwrap();
        assert_eq!(item.wire_tag(), 70);
        assert_eq!(item, GraphwarEvent::ChatMessageRequest(ge::ChatMessageRequestEvent {
            entity_id: 232,
            message: "hi".into(),
        }));
        assert!(client.event_queue.borrow().is_empty());
    }

    #[test]
    fn no_connection_skips_the_queue_for_chat_and_bot_requests() {
        let mut client = after_initial_state();
        let queue = client.event_queue.clone();
        let held = queue.borrow();
        client.send_chat_message("hi".into());
        assert_eq!((held.len(), held.staged_len()), (0, 0));
        client.request_add_bot(25);
        assert_eq!((held.len(), held.staged_len()), (0, 0));
    }

    // -- 12.6 update_function / fire_function -------------------------------

    #[test]
    fn input_with_no_turn_does_not_queue_even_if_player_list_is_nonempty() {
        let mut client = after_initial_state();
        let local = client.modules.borrow().get_module::<GraphwarLocalPlayerManager>().unwrap();
        local.borrow_mut().player_ids.push(3);
        let queue = client.event_queue.clone();
        let held = queue.borrow();
        client.update_function("x");
        assert_eq!((held.len(), held.staged_len()), (0, 0));
        client.fire_function("x");
        assert_eq!((held.len(), held.staged_len()), (0, 0));
    }

    // -- 12.7 wait_for_players ---------------------------------------------

    #[test]
    fn wait_for_players_releases_borrows_and_sleeps_after_the_last_frame() {
        use std::net::TcpStream;
        use crate::graphwar_player_manager::GraphwarPlayerManager;
        let mut core = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        let handler = core.get_module::<GraphwarClientConnectionHandler<TcpStream>>();
        let players = core.get_module::<GraphwarPlayerManager>();
        let entry_count = Rc::strong_count(&handler);
        let mut slept = 0;
        core.wait_for_players::<TcpStream>(|_| {
            assert_eq!(Rc::strong_count(&handler), entry_count + 1);
            handler.borrow_mut().connection_id = Some(7);
            assert_eq!(players.borrow_mut().players.insert(1, 7), None);
        }, |duration| {
            assert_eq!(duration, std::time::Duration::from_millis(1));
            assert_eq!(Rc::strong_count(&handler), entry_count + 1);
            slept += 1;
        });
        assert_eq!(slept, 1);
        assert_eq!(Rc::strong_count(&handler), entry_count);
    }

    #[test]
    fn wait_for_players_gets_the_current_connection_every_round() {
        use std::net::TcpStream;
        use crate::graphwar_player_manager::GraphwarPlayerManager;
        let mut first = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        let second = GraphwarGameClient::new((std::net::Ipv6Addr::LOCALHOST, 0).into(), None);
        let old = first.get_module::<GraphwarClientConnectionHandler<TcpStream>>();
        let new = second.get_module::<GraphwarClientConnectionHandler<TcpStream>>();
        new.borrow_mut().connection_id = Some(7);
        first.get_module::<GraphwarPlayerManager>().borrow_mut().players.insert(1, 7);
        let mut slept = 0;
        first.wait_for_players::<TcpStream>(|core| {
            assert_eq!(Rc::strong_count(&old), 3);
            core.modules.borrow_mut().add_module(new.clone());
        }, |duration| {
            assert_eq!(duration, std::time::Duration::from_millis(1));
            assert_eq!(Rc::strong_count(&old), 2);
            slept += 1;
            assert_eq!(slept, 1);
        });
        assert_eq!(Rc::strong_count(&old), 1);
        assert_eq!(slept, 1);
    }

    #[test]
    fn backend_keys_match_legacy_command_entry() {
        use crate::_scaffold::function_probe::{
            button_requests, on_command, ButtonRequest, CommandAction,
        };
        use crate::graphwar_backend::GraphwarBackend;
        use crate::graphwar_event::Event;

        let mut backend = GraphwarBackend::default();
        backend.function_text = "x+π".into();
        backend.client = Some(after_initial_state());
        for (name, expected) in [
            ("start_game", CommandAction::Queue(Event::GameStartRequest)),
            ("fire", CommandAction::FireRequest),
            ("", CommandAction::Ignored),
            ("Fire", CommandAction::Ignored),
            ("fire ", CommandAction::Ignored),
            ("Start_game", CommandAction::Ignored),
            ("start_game_", CommandAction::Ignored),
        ] {
            assert_eq!(GraphwarBackend::classify_button(name), expected);
            assert_eq!(on_command(name), expected);
            let calls = button_requests(&mut backend, name);
            let mut queue = backend.client.as_ref().unwrap().event_queue.borrow_mut();
            match expected {
                CommandAction::Queue(tag) => {
                    assert_eq!(calls, [ButtonRequest::StartGame]);
                    assert_eq!(queue.get_event().unwrap().wire_tag(), tag.wire_tag());
                }
                CommandAction::FireRequest => {
                    assert_eq!(calls, [ButtonRequest::Fire("x+π".into())]);
                }
                CommandAction::Ignored => assert!(calls.is_empty()),
            }
            assert!(queue.is_empty());
        }
    }

    // -- 12.9 回放时钟 ------------------------------------------------------

    /// 哨兵/取反：新建的 handler `frozen_now == None` ⇒ `is_paused` 假
    /// （`0x3d7685 cmp …0x3b9aca00` 的 `setne`）。
    #[test]
    fn is_paused_is_exactly_frozen_now_is_some() {
        let mut h = GraphwarTickHandler::default();
        assert!(!h.is_paused());
        h.set_elapsed_time(std::time::Duration::new(1_000, 5));
        assert!(h.is_paused());
        h.clear_now();
        assert!(!h.is_paused());
    }

    /// 第一次 `toggle_pause` = **冻结**到 now，base 不动；
    /// 第二次 = **解冻**，base 前进"暂停了多久"（`0x3d6100` → `0x3d6110`）。
    #[test]
    fn toggle_pause_freezes_then_shifts_the_base_by_the_pause_duration() {
        let mut h = GraphwarTickHandler::default();
        let start = h.base;
        let freeze = start + std::time::Duration::new(900, 250);
        with_samples([freeze], || h.toggle_pause());
        assert!(h.is_paused(), "切换后是暂停");
        assert_eq!(h.frozen_now, Some(freeze));
        assert_eq!(h.base, start, "冻结不动 base");
        let resume = start + std::time::Duration::new(903, 1_000);
        with_samples([resume], || h.toggle_pause());
        assert!(!h.is_paused(), "切换后是播放");
        assert_eq!(h.frozen_now, None, "解冻写回的是 1e9 哨兵");
        assert_eq!(h.base, start + std::time::Duration::new(3, 750), "base 前进暂停时长");
    }

    /// 仅限离线的 u64 纳秒计数，不能作为实际时钟的上限。
    #[test]
    fn nanosecond_helpers_carry_properly() {
        assert_eq!(nanos_between((2, 0), (1, 0)), 1_000_000_000);
        assert_eq!(nanos_between((1, 5), (1, 9)), 0, "反序夹成 0");
        assert_eq!(add_nanos((1, 999_999_999), 1), (2, 0));
        assert_eq!(add_nanos((0, 0), 1_500_000_000), (1, 500_000_000));
        assert_eq!(nanos_between((18_446_744_073, 709_551_616), (0, 0)), u64::MAX);
    }

    #[test]
    fn resume_adds_the_full_pause_duration_to_the_base() {
        use std::time::Duration;
        let mut h = GraphwarTickHandler::default();
        let start = h.base;
        let second = Duration::from_secs(1);
        let ns = Duration::from_nanos(1);
        // Instant has platform-specific limits. This long sample matches Linux x86_64.
        #[cfg(all(target_os = "linux", target_arch = "x86_64"))]
        let wide = Duration::new(18_446_744_073, 709_551_616); // 2^64 ns
        for (freeze, resume, shift) in [
            (second - ns, second, ns),
            (second, second - ns, Duration::ZERO),
            #[cfg(all(target_os = "linux", target_arch = "x86_64"))]
            (Duration::ZERO, wide, wide),
        ] {
            h.base = start;
            with_samples([start + freeze, start + resume], || {
                h.toggle_pause();
                assert_eq!(h.frozen_now, Some(start + freeze));
                h.toggle_pause();
            });
            assert_eq!(h.frozen_now, None);
            assert_eq!(h.base, start + shift);
        }
    }
