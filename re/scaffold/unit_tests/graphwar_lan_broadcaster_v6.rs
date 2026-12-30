    use super::*;
    use crate::_scaffold::lan_runtime::{is_group_target, LanTickSummary};
    use crate::_scaffold::re_meta::graphwar_lan_broadcaster_v6::{
        FD_NONE, OFF_ROOMS, OFF_ROOMS_HASHER, OFF_ROOMS_LEN, STRUCT_SIZE,
    };
    use crate::_scaffold::re_meta::graphwar_lan_vbox::LAN_BUCKET_BYTES as BUCKET_STRIDE;

    fn info(address: &str) -> GameInfo {
        GameInfo {
            room_name: "Graphwar Game".into(),
            game_state: crate::graphwar_game_state_manager::GraphwarGameState::Setup,
            current_player_count: 2,
            address: address.parse().unwrap(),
            axis_mode: crate::graphwar_mode_manager::AxisMode::EveryUnit,
            function_mode: crate::graphwar_mode_manager::FunctionMode::NormalFunction,
            turn_mode: crate::graphwar_turn_manager::TurnMode::SequentialTurns,
            time_mode: crate::graphwar_mode_manager::TimeMode::Timer1m,
            locked: false,
        }
    }

    fn addr(last: u8) -> SocketAddr {
        format!("127.0.0.1:3524{}", last).parse().unwrap()
    }

    #[test]
    fn group_and_bind_literals() {
        assert_eq!(GROUP_ADDR_V6, "ff02::1");
        assert_eq!(GROUP_ADDR_V6.len(), 7);
        assert_eq!(BIND_ADDR, "::");
        assert_eq!(LOCAL_ADDR, "::1");
        let b = GraphwarLanBroadcasterV6::new(55463);
        assert_eq!(b.group.port(), 55463);
        assert!(is_group_target(&b.group, 55463));
        assert!(!is_group_target(&b.group, 55464));
        assert!(!is_group_target(&addr(5), 55463));
    }

    #[test]
    fn broadcast_period_is_one_second() {
        let mut b = GraphwarLanBroadcasterV6::new(55463);
        let t0 = b.last_broadcast;
        b.publish(info("[::1]:35245"), 35245);
        assert!(!b.due_to_broadcast(t0));
        // 0.9 s：不发
        assert!(!b.due_to_broadcast(t0 + Duration::from_millis(900)));
        // 正好 1.0 s：**不发**（判据是 > 1s，不是 >=）
        assert!(!b.due_to_broadcast(t0 + Duration::from_secs(1)));
        // 1.001 s：发
        assert!(b.due_to_broadcast(t0 + Duration::from_millis(1001)));
        b.last_broadcast = t0 + Duration::from_millis(1001);
        assert!(!b.due_to_broadcast(t0 + Duration::from_millis(1001)));
    }

    #[test]
    fn stop_releases_only_the_bound_socket() {
        let _guard = crate::_scaffold::lan_runtime::socket_test_guard();
        let mut b = GraphwarLanBroadcasterV6::new(0);
        let local = b.bind("127.0.0.1:0".parse().unwrap()).unwrap();
        let room = info("[::1]:9876");
        let t = b.last_broadcast;
        b.room_info = Some(room.clone());
        assert!(b.ingest(addr(1), room.to_json().as_bytes(), t));
        for _ in 0..2 {
            b.stop();
            assert!(!b.is_live());
            assert_eq!(b.room_info(), Some(&room));
            assert_eq!(b.last_broadcast, t);
            assert_eq!(b.rooms.len(), 1);
        }
        assert_eq!(b.bind(local).unwrap(), local);
    }

    #[test]
    fn entry_ttl_is_ten_seconds() {
        let _guard = crate::_scaffold::lan_runtime::socket_test_guard();
        let t0 = Instant::now();
        let mut b = GraphwarLanBroadcasterV6::new(55463);
        b.bind("127.0.0.1:0".parse().unwrap()).unwrap();
        assert!(b.ingest(addr(1), info("[::1]:1").to_json().as_bytes(), t0));
        assert_eq!(b.rooms.len(), 1);
        assert_eq!(b.process_at(t0 + Duration::from_secs(9)).expired, 0);
        assert_eq!(b.rooms.len(), 1);
        assert_eq!(b.process_at(t0 + Duration::from_secs(10)).expired, 1);
        assert!(b.rooms.is_empty());
    }

    #[test]
    fn expiry_samples_the_clock_for_each_sender() {
        use std::cell::Cell;
        let _guard = crate::_scaffold::lan_runtime::socket_test_guard();
        let mut b = GraphwarLanBroadcasterV6::new(0);
        b.bind("127.0.0.1:0".parse().unwrap()).unwrap();
        let t0 = Instant::now();
        for sender in [addr(1), addr(2)] {
            assert!(b.ingest(sender, info("[::1]:1").to_json().as_bytes(), t0));
        }
        let calls = Cell::new(0);
        let mut tick = LanTickSummary::default();
        b.process_io(
            || {
                let n = calls.get();
                calls.set(n + 1);
                t0 + Duration::from_nanos(9_999_999_999 + n)
            },
            |_, _| Err(io::ErrorKind::WouldBlock.into()),
            |_, _, _| panic!("no room was published"),
            &mut tick,
        );
        assert_eq!((calls.get(), tick.expired, b.rooms.len()), (2, 1, 1));
    }

    #[test]
    fn dedup_is_by_sender_address() {
        let t0 = Instant::now();
        let mut b = GraphwarLanBroadcasterV6::new(55463);
        let mut a = info("[::1]:1");
        let mut c = info("[::1]:2");
        a.room_name = "A".into();
        c.room_name = "C".into();
        assert!(b.ingest(addr(1), a.to_json().as_bytes(), t0));
        assert!(b.ingest(addr(1), c.to_json().as_bytes(), t0));
        assert_eq!(b.rooms.len(), 1, "同一发送方覆盖，不新增");
        assert_eq!(b.get_game_info(&addr(1)).unwrap().room_name, "C");
        // 换个发送方、同样房名 ⇒ 两条
        assert!(b.ingest(addr(2), c.to_json().as_bytes(), t0));
        assert_eq!(b.rooms.len(), 2);
        assert!(b.get_game_info(&addr(3)).is_none());
    }

    #[test]
    fn broadcast_address_is_loopback_with_port() {
        assert_eq!(local_broadcast_address(35245).to_string(), "[::1]:35245");
        let mut b = GraphwarLanBroadcasterV6::new(55463);
        b.publish(info("127.0.0.1:1"), 35245);
        let payload = b.broadcast_payload().unwrap();
        assert!(payload.contains("\"address\":\"[::1]:35245\""), "{payload}");
        assert!(!payload.contains('\n'), "无换行");
    }

    #[test]
    fn inactive_socket_does_not_expire_or_publish() {
        let mut b = GraphwarLanBroadcasterV6::new(55463);
        let t0 = b.last_broadcast;
        b.publish(info("[::1]:0"), 35245);
        assert!(b.ingest(addr(1), info("[::1]:1").to_json().as_bytes(), t0));
        assert_eq!(
            b.process_at(t0 + Duration::from_secs(11)),
            LanTickSummary::default()
        );
        let mut tick = LanTickSummary {
            received: 1,
            expired: 2,
            broadcast_sent: true,
            socket_closed_on_error: true,
        };
        b.process_io(
            || panic!("inactive socket read the clock"),
            |_, _| panic!("inactive socket received"),
            |_, _, _| panic!("inactive socket sent"),
            &mut tick,
        );
        assert_eq!(tick, LanTickSummary::default());
        assert!(b.get_game_info(&addr(1)).is_some());
        assert_eq!(b.last_broadcast, t0);
    }

    #[cfg(all(target_pointer_width = "64", any(unix, windows)))]
    #[test]
    fn handler_and_room_layout_match_native_image() {
        use std::mem::{offset_of, size_of};
        type Lan = GraphwarLanBroadcasterV6;
        assert_eq!(size_of::<Option<GameInfo>>(), 0x48);
        let (size, multicast, socket, port) = if cfg!(windows) {
            (0xc8, 0xb0, 0xa8, 0xc0)
        } else {
            (STRUCT_SIZE, 0xa8, 0xb8, 0xbc)
        };
        assert_eq!(size_of::<Lan>(), size);
        assert_eq!(size_of::<Option<Lan>>(), size);
        assert_eq!(offset_of!(Lan, room_info), 0);
        assert_eq!(offset_of!(Lan, last_broadcast), 0x48);
        assert_eq!(offset_of!(Lan, group), 0x58);
        assert_eq!(offset_of!(Lan, rooms), OFF_ROOMS);
        assert_eq!(offset_of!(Lan, multicast), multicast);
        assert_eq!(offset_of!(Lan, socket), socket);
        assert_eq!(offset_of!(Lan, port), port);
        assert_eq!(size_of::<(SocketAddr, LanGameInfoInt)>(), BUCKET_STRIDE);
        assert_eq!(offset_of!(LanGameInfoInt, seen_at), 72);
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn lan_stdout_matches_the_two_images() {
        let _guard = crate::_scaffold::lan_runtime::socket_test_guard();
        let child = std::process::Command::new(std::env::current_exe().unwrap())
            .args(["lan_lifetime_matches_supplied_binaries", "--nocapture"])
            .env("LC_ALL", "C")
            .output()
            .unwrap();
        assert!(child.status.success(), "{child:?}");
        let prefix = "] src/graphwar_lan_broadcaster_v6.rs:";
        let mut expected = Vec::new();
        for line in include_str!("../../fixtures/lan_lifetime_truth.jsonl").lines() {
            let row: serde_json::Value = serde_json::from_str(line).unwrap();
            for step in row["steps"].as_array().unwrap() {
                if step[0] == "stdout" {
                    let log = step[1].as_str().unwrap();
                    let body = log.split_once(prefix).unwrap().1;
                    expected.push(body.strip_suffix('\n').unwrap().to_owned());
                }
            }
        }
        assert_eq!(expected.len(), 4);
        let output = String::from_utf8(child.stdout).unwrap();
        let actual: Vec<_> = output
            .lines()
            .filter_map(|line| line.split_once(prefix).map(|(_, body)| body))
            .collect();
        assert_eq!(actual, expected);
    }

    /// Replay the two original ELFs' observations with synthetic UDP boundaries.
    /// Real loopback descriptors stand in for the recorded fds. Forced join and
    /// nonblocking failures are observations of the original, not local OS tests.
    #[test]
    fn lan_lifetime_matches_supplied_binaries() {
        use crate::graphwar_backend::GraphwarBackend;
        use serde_json::Value;
        use std::collections::VecDeque;

        fn socket(v: &Value) -> SocketAddr {
            let ip: IpAddr = v[0].as_str().unwrap().parse().unwrap();
            let port = v[1].as_u64().unwrap() as u16;
            match ip {
                IpAddr::V4(_) => SocketAddr::new(ip, port),
                IpAddr::V6(ip) => SocketAddr::V6(SocketAddrV6::new(
                    ip,
                    port,
                    v[2].as_u64().unwrap() as u32,
                    v[3].as_u64().unwrap() as u32,
                )),
            }
        }

        let _guard = crate::_scaffold::lan_runtime::socket_test_guard();
        let mut backend = GraphwarBackend::default();
        let local = "127.0.0.1:0".parse::<SocketAddr>().unwrap();
        let occupied = UdpSocket::bind(local).unwrap();
        let mut packets = VecDeque::new();
        let origin = Instant::now();
        for (i, line) in include_str!("../../fixtures/lan_lifetime_truth.jsonl")
            .lines()
            .enumerate()
        {
            let row: Value = serde_json::from_str(line).unwrap();
            let now = origin + Duration::from_nanos(row["at"].as_u64().unwrap());
            let fail = row["fail"].as_str();
            let steps = row["steps"].as_array().unwrap();
            let bind = if fail == Some("bind") {
                occupied.local_addr().unwrap()
            } else {
                local
            };
            for pair in row["push"].as_array().into_iter().flatten() {
                let hex = pair[1].as_str().unwrap();
                let data: Vec<_> = (0..hex.len())
                    .step_by(2)
                    .map(|i| u8::from_str_radix(&hex[i..i + 2], 16).unwrap())
                    .collect();
                packets.push_back((socket(&pair[0]), data));
            }
            match row["action"].as_str().unwrap() {
                "start" => {
                    let mut called = false;
                    let port = row["value"].as_u64().unwrap() as u16;
                    let _ = backend.install_lan(port, |lan| {
                        called = true;
                        lan.last_broadcast = now;
                        lan.bind(bind)
                    });
                    assert_eq!(called, steps.first().is_some_and(|s| s == "new"));
                }
                "rebind" => {
                    let result = backend.lan_broadcaster.as_mut().unwrap().bind(bind);
                    assert_eq!(result.is_err(), fail == Some("bind"));
                }
                "stop" => backend.stop_lan_broadcaster(),
                "set" => backend.lan_broadcaster.as_mut().unwrap().set_room_info(
                    row["value"].as_str().unwrap().to_owned(),
                    GameState::Setup,
                    2,
                    35245,
                    AxisMode::OnlyMain,
                    FunctionMode::NormalFunction,
                    TurnMode::SimultaneousTurns,
                    TimeMode::Timer2m,
                    true,
                ),
                "process" => {
                    let mut read = None;
                    let mut sent = None;
                    let mut tick = LanTickSummary::default();
                    backend.lan_broadcaster.as_mut().unwrap().process_io(
                        || now,
                        |_, buf| {
                            read = Some(buf.len());
                            if let Some((from, data)) = packets.pop_front() {
                                buf[..data.len()].copy_from_slice(&data);
                                Ok((data.len(), from))
                            } else if fail == Some("recv") {
                                Err(io::Error::from_raw_os_error(9))
                            } else {
                                Err(io::ErrorKind::WouldBlock.into())
                            }
                        },
                        |_, data, addr| {
                            sent = Some((addr, data.to_vec()));
                            if fail == Some("send") {
                                Err(io::ErrorKind::NetworkUnreachable.into())
                            } else {
                                Ok(data.len())
                            }
                        },
                        &mut tick,
                    );
                    assert_eq!(
                        read,
                        steps
                            .iter()
                            .find(|s| s[0] == "recv")
                            .map(|s| s[2].as_u64().unwrap() as usize),
                        "step {i}"
                    );
                    assert_eq!(
                        sent,
                        steps
                            .iter()
                            .find(|s| s[0] == "send")
                            .map(|s| (socket(&s[2]), s[3].as_str().unwrap().as_bytes().to_vec())),
                        "step {i}"
                    );
                    assert_eq!(tick.broadcast_sent, sent.is_some() && fail != Some("send"));
                    assert_eq!(
                        tick.socket_closed_on_error,
                        steps.iter().any(|s| s[0] == "close")
                    );
                }
                action => panic!("unknown action {action}"),
            }
            assert_eq!(row["pending"], packets.len());
            let after = &row["after"];
            assert_eq!(
                backend.lan_broadcaster.is_none(),
                after.is_null(),
                "step {i}"
            );
            if let Some(lan) = &backend.lan_broadcaster {
                assert_eq!(lan.is_live(), after["fd"] != FD_NONE, "step {i}");
                assert_eq!(lan.group, socket(&after["target"]));
                assert_eq!(after["port"], lan.port);
                assert_eq!(
                    after["last"],
                    (lan.last_broadcast - origin).as_nanos() as u64
                );
                assert_eq!(after["room"], lan.has_room_info());
                let games = after["games"].as_array().unwrap();
                assert_eq!(lan.rooms.len(), games.len(), "step {i}");
                for room in games {
                    let key = socket(&room[0]);
                    let game = lan.get_game_info(&key).unwrap();
                    assert_eq!(room[1], game.room_name);
                    assert_eq!(game.address, socket(&room[2]));
                    assert_eq!(
                        room[3],
                        (lan.rooms[&key].seen_at - origin).as_nanos() as u64
                    );
                }
            }
        }
    }

    #[test]
    fn struct_layout_constants() {
        assert_eq!(STRUCT_SIZE, 0xc0);
        assert_eq!(BUCKET_STRIDE, 0x78);
        assert_eq!(OFF_ROOMS, 0x78);
        assert_eq!(OFF_ROOMS_LEN, 0x90);
        assert_eq!(OFF_ROOMS_HASHER, 0x98);
        assert_eq!(RECV_BUF, 1000);
        assert_eq!(FD_NONE, -1);
    }
