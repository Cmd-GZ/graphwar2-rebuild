    use super::*;
    use crate::_scaffold::re_meta::graphwar_server_broker_handler::{
        function_named, BACKEND_OFFSET, BUCKET_STRIDE, FUNCTIONS, LOC_PROCESS, LOC_STOP,
        LOC_THREAD_BODY, MODULE_PATH, TIME_PROBE_THRESHOLD_SECS, TYPE_NAME,
    };

    #[test]
    fn polling_overwrites_the_previous_observation() {
        let mut handler = GraphwarServerBrokerHandler::new();
        let mut tick = BrokerTickSummary {
            frames_read: 9,
            inserted: 4,
            removed: 3,
            unexpected: 2,
            disconnected: true,
        };
        handler.process(&mut tick);
        assert_eq!(tick, BrokerTickSummary::default());
        let event = serde_json::from_str(&info_event("[::1]:1")).unwrap();
        handler.process_events(Some(vec![event]), &mut tick);
        assert_eq!(tick, BrokerTickSummary {
            frames_read: 1,
            inserted: 1,
            ..Default::default()
        });
        assert_eq!(handler.len(), 1);
        handler.process_events(None, &mut tick);
        assert_eq!(tick, BrokerTickSummary {
            disconnected: true,
            ..Default::default()
        });
        assert!(handler.is_empty());
        handler.process_events(Some(Vec::new()), &mut tick);
        assert_eq!(tick, BrokerTickSummary::default());
    }

    fn addr(s: &str) -> SocketAddr {
        s.parse().unwrap()
    }

    fn info_event(address: &str) -> String {
        crate::_scaffold::broker::game_info_event(&GameInfo {
            room_name: "Room".into(),
            game_state: crate::graphwar_game_state_manager::GraphwarGameState::Setup,
            current_player_count: 1,
            address: address.parse().unwrap(),
            axis_mode: crate::graphwar_mode_manager::AxisMode::EveryUnit,
            function_mode: crate::graphwar_mode_manager::FunctionMode::NormalFunction,
            turn_mode: crate::graphwar_turn_manager::TurnMode::SequentialTurns,
            time_mode: crate::graphwar_mode_manager::TimeMode::Timer1m,
            locked: false,
        })
    }

    /// 夹具通过 Linux 0x437ce0 的真实解析路径生成，见 tools/broker_address_oracle.py。
    #[test]
    fn broker_address_selection_matches_linux_thread() {
        for line in include_str!("../../fixtures/broker_address_truth.jsonl").lines() {
            let sample: serde_json::Value = serde_json::from_str(line).unwrap();
            let target = if let Some(direct) = sample["override"].as_str() {
                assert_eq!(sample["calls"], serde_json::json!(["connect"]));
                BrokerEndpoint::Direct(addr(direct)).resolve(&OnceLock::new())
            } else {
                assert_eq!(sample["url"], DEFAULT_BROKER_URL);
                if sample.get("error").is_some() {
                    assert!(!sample["calls"]
                        .as_array()
                        .unwrap()
                        .iter()
                        .any(|op| op == "connect"));
                    None
                } else {
                    parse_global_server_address(sample["body"].as_str().unwrap()).ok()
                }
            };
            assert_eq!(serde_json::json!(target), sample["target"], "{line}");
            if target.is_some() {
                assert_eq!(sample["seconds"], BROKER_CONNECT_TIMEOUT_SECS);
                assert_eq!(sample["nanos"], 0);
            }
        }
    }

    #[test]
    fn broker_failures_match_both_original_streams() {
        for line in include_str!("../../fixtures/broker_output_truth.jsonl").lines() {
            let row: serde_json::Value = serde_json::from_str(line).unwrap();
            let sample = &row["case"];
            let target;
            let failure = match sample["error"].as_str() {
                Some("get") => BrokerFailure::Get,
                Some("text") => BrokerFailure::Text,
                None if sample["target"].is_string() => {
                    target = addr(sample["target"].as_str().unwrap());
                    BrokerFailure::Connect(&target)
                }
                None => BrokerFailure::Parse(sample["body"].as_str().unwrap()),
                Some(other) => panic!("unexpected phase {other}"),
            };
            let actual = failure.format_line("2026-01-01 00:00:00.123 UTC");
            assert_eq!(format!("{actual}\n"), row["line"]);
        }
    }

    #[test]
    fn handler_layout_and_table_match_both_originals() {
        assert_eq!(FUNCTIONS.len(), 6);
        assert_eq!(function_named("get_game_info").unwrap().3, Some(0x458030));
        assert_eq!(function_named("new").unwrap().3, Some(0x4585e0));
        assert_eq!(function_named("stop").unwrap().3, Some(0x4586d0));
        assert_eq!(function_named("start").unwrap().3, Some(0x4587f0));
        assert_eq!(function_named("process").unwrap().3, Some(0x4588d0));
        assert_eq!(BACKEND_OFFSET, 0x228);
        #[cfg(target_pointer_width = "64")]
        {
            use std::mem::{offset_of, size_of};
            type Handler = GraphwarServerBrokerHandler;
            assert_eq!(offset_of!(Handler, connection), 0);
            assert_eq!(offset_of!(Handler, rooms), 8);
            assert_eq!(size_of::<Handler>(), 56);
            assert_eq!(size_of::<Option<Handler>>(), 56);
            assert_eq!(size_of::<(SocketAddr, GameInfo)>(), BUCKET_STRIDE);
        }
    }

    #[test]
    fn backend_stop_releases_the_last_or_the_penultimate_reference() {
        use crate::graphwar_backend::GraphwarBackend;
        use serde_json::Value;
        let cases: Vec<Value> = include_str!("../../fixtures/broker_lifetime_truth.jsonl")
            .lines()
            .map(|line| serde_json::from_str(line).unwrap())
            .collect();
        for pending in [true, false] {
            let mut b = GraphwarBackend::default();
            let mut handler = GraphwarServerBrokerHandler::new();
            let worker = Arc::clone(&handler.connection);
            let observer = Arc::downgrade(&worker);
            handler.apply_event(&info_event("[::1]:2"));
            handler.stop();
            assert_eq!(handler.len(), 1, "only the backend drops the map");
            b.broker = Some(handler);
            assert_eq!(cases[1]["spawn_refs"], observer.strong_count());
            assert!(!b.start_server_broker_handler_live(Some(addr("127.0.0.1:1"))));
            assert_eq!(cases[2]["installed"], b.live_broker_running());
            let worker = pending.then_some(worker);
            assert!(b.live_broker_running());
            b.stop_server_broker_handler();
            assert!(!b.live_broker_running());
            assert_eq!(observer.strong_count(), usize::from(pending));
            if pending {
                assert_eq!(cases[3]["remaining"], observer.strong_count());
            } else {
                assert!(cases
                    .iter()
                    .any(|c| c["steps"] == serde_json::json!(["stop", "drop_slow"])));
            }
            drop(worker);
            assert!(observer.upgrade().is_none());
        }
    }

    #[test]
    fn original_tcp_batches_drive_the_live_decoder_and_table() {
        use crate::graphwar_stream_buffer::PeekRead;
        use std::collections::VecDeque;
        use std::io::{self, Read};

        #[derive(Default)]
        struct Feed {
            data: VecDeque<u8>,
            peeks: usize,
            eof: bool,
        }
        impl PeekRead for Feed {
            fn peek(&mut self, buf: &mut [u8]) -> io::Result<usize> {
                self.peeks += usize::from(buf.len() == 2);
                if self.data.is_empty() && !self.eof {
                    return Err(io::ErrorKind::WouldBlock.into());
                }
                let n = self.data.len().min(buf.len());
                buf[..n].copy_from_slice(&self.data.make_contiguous()[..n]);
                Ok(n)
            }

            fn read_exact(&mut self, buf: &mut [u8]) -> io::Result<()> {
                Read::read_exact(&mut self.data, buf)
            }
        }

        let mut client = ServerBrokerRequestConnectionClient {
            connected_at: std::time::Instant::now(),
            peer_addr: addr("192.0.2.44:8081"),
            stream: Feed::default(),
        };
        let mut handler = GraphwarServerBrokerHandler::new();
        let mut tail = Vec::new();
        for line in include_str!("../../fixtures/broker_events_truth.jsonl").lines() {
            let r: serde_json::Value = serde_json::from_str(line).unwrap();
            let label = r["case"].as_str().unwrap();
            if r["drained"] == "skipped" {
                assert_eq!(handler.process_observed(), BrokerTickSummary::default());
                continue;
            }
            let wire = &mut client.stream;
            wire.peeks = 0;
            wire.eof = r["eof"].as_bool().unwrap();
            for _ in 0..r["repeat"].as_u64().unwrap() {
                for text in r["frames"].as_array().unwrap() {
                    // 原版夹具也含无法解码的 JSON，直接重放输入字节。
                    let data = text.as_str().unwrap().as_bytes();
                    tail.extend_from_slice(&u16::try_from(data.len()).unwrap().to_be_bytes());
                    tail.extend_from_slice(data);
                }
            }
            wire.data
                .extend(tail.drain(..tail.len() - r["cut"].as_u64().unwrap() as usize));
            let events = client.process();
            assert_eq!(
                r["drained"],
                serde_json::json!(events.as_ref().map(Vec::len)),
                "{label}"
            );
            assert_eq!(r["peeks"], client.stream.peeks, "{label}");
            assert_eq!(r["remaining"], client.stream.data.len(), "{label}");
            let mut tick = BrokerTickSummary::default();
            handler.process_events(events, &mut tick);
            assert_eq!(r["closed"], tick.disconnected, "{label}");
            assert_eq!(r["unexpected"], tick.unexpected > 0, "{label}");
            let mut rooms: Vec<_> = handler.rooms.values().map(|info| &info.room_name).collect();
            rooms.sort();
            assert_eq!(r["rooms"], serde_json::json!(rooms), "{label}");
        }
    }

    #[test]
    fn room_table_is_keyed_by_the_room_address_not_the_sender() {
        let mut h = GraphwarServerBrokerHandler::new();
        assert_eq!(
            h.apply_event(&info_event("[::1]:35245")),
            Some(Applied::Inserted)
        );
        assert_eq!(h.len(), 1);
        assert_eq!(
            h.get_game_info(&addr("[::1]:35245")).unwrap().room_name,
            "Room"
        );
        // 同一房间地址再来一次 ⇒ 覆盖，条数不变
        assert_eq!(
            h.apply_event(&info_event("[::1]:35245")),
            Some(Applied::Inserted)
        );
        assert_eq!(h.len(), 1);
        // GameRemoved ⇒ 删
        assert_eq!(
            h.apply_event(&crate::_scaffold::broker::game_removed_event("[::1]:35245")),
            Some(Applied::Removed)
        );
        assert!(h.is_empty());
        // 删不存在的 ⇒ false
        assert_eq!(
            h.apply_event(&crate::_scaffold::broker::game_removed_event("[::1]:1")),
            Some(Applied::NotFound)
        );
    }

    #[test]
    fn unexpected_variants_are_distinct_from_invalid_addresses() {
        let mut h = GraphwarServerBrokerHandler::new();
        assert_eq!(
            h.apply_event(r#"{"TickRequest":{}}"#),
            Some(Applied::Unexpected)
        );
        assert_eq!(
            h.apply_event(&info_event("[::1]:1").replace("[::1]:1", "not-an-address")),
            None
        );
        assert!(h.is_empty());
    }

    #[test]
    fn trace_constants() {
        assert_eq!(LOC_STOP.1, 90);
        assert_eq!(LOC_PROCESS.1, 98);
        assert_eq!(LOC_THREAD_BODY.1, 60);
        assert_eq!(BUCKET_STRIDE, 0x68);
        assert!((TIME_PROBE_THRESHOLD_SECS - 0.005).abs() < 1e-12);
        assert_eq!(MODULE_PATH, "graphwarrust::graphwar_server_broker_handler");
        assert_eq!(TYPE_NAME, "GraphwarServerBrokerHandler");
    }
