    use super::*;
    use crate::_scaffold::remote::ModuleContainerRemoteHost;
    use crate::_scaffold::events::Event;
    use std::rc::Rc;

    #[derive(Default)]
    struct FakeSock {
        /// 未消费的输入字节（帧层看到的"网络流"）。
        rx: Vec<u8>,
        pos: usize,
        /// 写下去的字节（**共享**给测试，因为 disconnect 会把槽置 None）。
        tx: Arc<Mutex<Vec<u8>>>,
        /// `true` ⇒ 每次 `write` 都返回 Err（模拟已断）。
        write_fails: bool,
        nonblocking: bool,
    }

    impl PeekRead for FakeSock {
        fn peek(&mut self, buf: &mut [u8]) -> io::Result<usize> {
            let avail = self.rx.len() - self.pos;
            let n = buf.len().min(avail);
            buf[..n].copy_from_slice(&self.rx[self.pos..self.pos + n]);
            Ok(n)
        }

        fn read_exact(&mut self, buf: &mut [u8]) -> io::Result<()> {
            let avail = self.rx.len() - self.pos;
            if avail < buf.len() {
                return Err(io::Error::new(io::ErrorKind::UnexpectedEof, "short"));
            }
            buf.copy_from_slice(&self.rx[self.pos..self.pos + buf.len()]);
            self.pos += buf.len();
            Ok(())
        }
    }

    impl Write for FakeSock {
        fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
            if self.write_fails {
                return Err(io::Error::new(io::ErrorKind::BrokenPipe, "dead"));
            }
            self.tx.lock().unwrap().extend_from_slice(buf);
            Ok(buf.len())
        }

        fn flush(&mut self) -> io::Result<()> {
            Ok(())
        }
    }

    impl Transport for FakeSock {
        fn connect_timeout(target: &SocketAddr, timeout: Duration) -> io::Result<Self> {
            assert_eq!(timeout, Duration::from_secs(30));
            if *target == addr() {
                Ok(FakeSock::default())
            } else {
                Err(io::Error::new(io::ErrorKind::ConnectionRefused, "no"))
            }
        }

        fn set_nonblocking(&mut self, nonblocking: bool) -> io::Result<()> {
            self.nonblocking = nonblocking;
            Ok(())
        }
    }

    fn addr() -> SocketAddr {
        // 测试用本机地址，与回放初始化使用的 IPv6 回环地址相同。
        "[::1]:44444".parse().unwrap()
    }

    fn sock_with_tx(tx: &Arc<Mutex<Vec<u8>>>, write_fails: bool) -> FakeSock {
        FakeSock {
            tx: Arc::clone(tx),
            write_fails,
            ..FakeSock::default()
        }
    }

    fn handler(
        tx: &Arc<Mutex<Vec<u8>>>,
        write_fails: bool,
        state: ConnectionState,
        connected: u32,
    ) -> GraphwarClientConnectionHandler<FakeSock> {
        GraphwarClientConnectionHandler {
            connection_id: (connected == 1).then_some(7),
            addr: addr(),
            weak_self: Weak::new(),
            tcp_stream: Arc::new(Mutex::new(Some(sock_with_tx(tx, write_fails)))),
            event_queue: Rc::new(RefCell::new(GraphwarEventQueue::new())),
            modules: Weak::new(),
            connection_state: Arc::new(Mutex::new(state)),
            join_handle: None,
            latched: false,
        }
    }

    /// `0x45995a cmp qword [rsi],0x8000000000000007` + `0x459962/0x459968`：
    /// tag 7 才写 `connected=1`(`+0x00`) 与 `connection_id`(`+0x04`)；否则 `0x45996c` 的
    /// `panic!("explicit panic")`（Location 249:18，msg 长 `0xe`）。
    #[test]
    fn handle_connected_to_server_writes_two_u32_on_tag7_only() {
        let tx: Arc<Mutex<Vec<u8>>> = Arc::new(Mutex::new(Vec::new()));
        let mut h = handler(&tx, false, ConnectionState::Connecting, 0);
        h.handle_connected_to_server(&GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent {
            connection_id: 0x1234,
        }));
        assert_eq!(h.connection_id, Some(0x1234));
        // 证据：边界审计的 `Location` 行 249 是 `panic!`，所以非 7 一定 panic
        assert!(std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            h.handle_connected_to_server(&GraphwarEvent::TickRequest(ge::TickRequestEvent {}));
        }))
        .is_err());
        // 失败那次不许改字段（panic 在写之前：0x45995d 跳走）
        assert_eq!(h.connection_id, Some(0x1234));
    }

    /// `0x4388ee mov byte [r15+0x15],3`（Err 臂）与 `0x438a0e mov byte [r15+0x15],2`（Ok 臂）。
    #[test]
    fn connect_worker_updates_the_actual_shared_stream_and_state() {
        let tx = Arc::new(Mutex::new(Vec::new()));
        let mut h = handler(&tx, false, ConnectionState::Disconnected, 0);
        h.addr.set_port(0);
        h.latched = true;
        h.connect();
        h.join_handle.take().unwrap().join().unwrap();
        assert!(!h.latched);
        assert_eq!(*h.connection_state.lock().unwrap(), ConnectionState::Failed);
        assert!(Arc::ptr_eq(&h.tcp_stream.lock().unwrap().as_ref().unwrap().tx, &tx));

        h.addr = addr();
        h.connect();
        h.join_handle.take().unwrap().join().unwrap();
        assert_eq!(*h.connection_state.lock().unwrap(), ConnectionState::Connected);
        let stream = h.tcp_stream.lock().unwrap();
        let socket = stream.as_ref().unwrap();
        assert!(socket.nonblocking);
        assert!(!Arc::ptr_eq(&socket.tx, &tx));
    }

    #[test]
    fn shared_queue_forwards_original_bodies_with_both_version_strings() {
        // tools/event_queue_oracle.py pumps these 26 events through 0x3d3630.
        // The last two reach the pump but have no forwarding subscription.
        let tags = [
            1, 4, 8, 9, 11, 12, 16, 17, 18, 19, 20, 21, 22, 31, 32, 34, 38, 50, 52, 54, 59, 66,
            68, 70, 72, 73,
        ];
        let rows: Vec<serde_json::Value> = include_str!("../../fixtures/event_layout_truth.jsonl")
            .lines()
            .map(|row| serde_json::from_str(row).unwrap())
            .collect();
        for buffered in [false, true] {
            let tx = Arc::new(Mutex::new(Vec::new()));
            let queue = Rc::new(RefCell::new(GraphwarEventQueue::new()));
            let mut handler = GraphwarEventHandler::new(queue.clone());
            let conn = GraphwarClientConnectionHandler::<FakeSock>::new(
                &mut handler, queue.clone(), Weak::new(), addr(),
            );
            *conn.borrow().tcp_stream.lock().unwrap() = Some(sock_with_tx(&tx, false));
            queue.borrow_mut().set_buffering(buffered);

            let mut expected = Vec::new();
            for tag in tags {
                let raw = rows[tag]["event"].as_str().unwrap().as_bytes();
                let event = GraphwarEvent::deserialize(raw).unwrap();
                assert_eq!(usize::from(event.wire_tag()), tag);
                assert_eq!(event.is_client_request(), tag < 72);
                queue.borrow_mut().add_event(event);
                if tag < 72 {
                    expected.extend((raw.len() as u16).to_be_bytes());
                    expected.extend(raw);
                }
            }
            if buffered {
                assert!(handler.process_observed().is_empty());
                assert!(tx.lock().unwrap().is_empty());
                queue.borrow_mut().send_buffer();
            }
            assert_eq!(handler.process_observed().len(), 24);
            assert!(queue.borrow().is_empty());
            assert_eq!(*tx.lock().unwrap(), expected);
        }
    }

    /// `0x4592eb cmp dword [rdi],1` 决定要不要发事件；`0x45944c` 无条件写 0；
    /// `0x4593ed mov dword [r13+0x18],-1` ⇒ 槽变 `None`。
    #[test]
    fn disconnect_sends_tag6_only_after_handshake_and_keeps_the_id() {
        // connected == 1：发一条，然后槽 None + state 0
        let tx = Arc::new(Mutex::new(Vec::new()));
        let mut h = handler(&tx, false, ConnectionState::Connected, 1);
        h.disconnect();
        assert_eq!(*h.connection_state.lock().unwrap(), ConnectionState::Disconnected);
        assert_eq!(h.connection_id, Some(7));
        assert!(h.tcp_stream.lock().unwrap().is_none());
        let bytes = tx.lock().unwrap().clone();
        // 帧层：2 字节大端长度 + 负载（`src/graphwar_stream_buffer.rs` §3 事实 1）
        assert_eq!(
            u16::from_be_bytes([bytes[0], bytes[1]]) as usize,
            bytes.len() - 2
        );
        let text = String::from_utf8(bytes[2..].to_vec()).unwrap();
        assert!(
            text.starts_with("{\"ConnectionRemoved\":{\"connection_id\":7"),
            "实际负载 {text}"
        );

        // connected == 0：一个字节都不写（0x4592eb jne 直接跳到 0x4593a0）
        let tx2 = Arc::new(Mutex::new(Vec::new()));
        let mut h2 = handler(&tx2, false, ConnectionState::Connected, 0);
        h2.disconnect();
        assert!(tx2.lock().unwrap().is_empty());
        assert_eq!(*h2.connection_state.lock().unwrap(), ConnectionState::Disconnected);
    }

    /// `0x459700 test rax,rax`（写成功）与 `0x459705 cmp byte [r14],0`（未握手）
    /// 两条都**不**派发；只有"写失败 + 已握手"才 `0x459735 call 0x3e2830`。
    #[test]
    fn forward_event_dispatches_connection_removed_only_on_write_failure_while_connected() {
        let (container, host) = ModuleContainerRemoteHost::with_default_modules();
        for (fail, connected, removed) in [(false, 1, false), (true, 0, false), (true, 1, true)] {
            let tx = Arc::new(Mutex::new(Vec::new()));
            let mut h = handler(&tx, fail, ConnectionState::Connected, connected);
            h.modules = Rc::downgrade(&container);
            let seen = Rc::new(std::cell::Cell::new(false));
            let traced = seen.clone();
            let probe = crate::_scaffold::receive_probe::ReceiveProbe::new(&h.event_queue, move |event| {
                assert!(matches!(event, GraphwarEvent::ConnectionRemoved(e)
                    if e.connection_id == 7 && e.reason.is_none()));
                assert!(!traced.replace(true));
            });
            probe.during(|| h.forward_event(&GraphwarEvent::TickRequest(ge::TickRequestEvent {})));
            assert_eq!(seen.get(), removed);
        }
        assert_eq!(
            host.game_state_manager().borrow().game_state(),
            GameState::Disconnected
        );
    }

    /// `0x45987e movzx eax,byte [r14+0x15]` —— **原样**返回，不做合法性映射。
    #[test]
    fn get_connection_state_returns_the_raw_byte() {
        let tx = Arc::new(Mutex::new(Vec::new()));
        for s in [
            ConnectionState::Disconnected,
            ConnectionState::Connecting,
            ConnectionState::Connected,
            ConnectionState::Failed,
        ] {
            let h = handler(&tx, false, s, 0);
            assert_eq!(h.get_connection_state(), s);
        }
    }

    #[test]
    fn either_terminal_state_consumes_the_handle_before_a_join_failure() {
        let tx = Arc::new(Mutex::new(Vec::new()));
        for state in [ConnectionState::Connected, ConnectionState::Failed] {
            let mut h = handler(&tx, false, state, 0);
            h.join_handle = Some(std::thread::spawn(|| panic!("worker stopped")));
            let error = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| h.tick()))
                .expect_err("tick must report the failed worker");
            let message = error.downcast_ref::<String>().expect("join failure message");
            assert!(message.starts_with(MSG_JOIN_FAILED), "{message}");
            assert!(h.latched);
            assert!(h.join_handle.is_none());
            assert!(h.event_queue.borrow().is_empty());
            h.tick();
            assert!(h.event_queue.borrow().is_empty());
        }
    }

    /// `0x459f46 cmp al,2 / jb`：状态 0/1 ⇒ 什么都不做（闩锁也不置）。
    #[test]
    fn tick_idles_for_state_below_2() {
        let tx = Arc::new(Mutex::new(Vec::new()));
        for s in [ConnectionState::Disconnected, ConnectionState::Connecting] {
            let mut h = handler(&tx, false, s, 0);
            h.tick();
            assert!(!h.latched, "0x459f48 jb 直接跳到 0x45a054，不置闩锁");
            assert_eq!(h.event_queue.borrow().len(), 0);
        }
    }

    /// state == 2（`0x459f51 cmp eax,2 / jne`）：闩锁置 1 + 入队一条
    /// `NewConnectionRequest`（判别值 4，构造点 `0x504430` 写 `0x8000000000000004`）；
    /// 第二次 tick 因闩锁**不再入队**（`0x459f34 cmp byte [rdi+0x68],0 / jne`）。
    #[test]
    fn tick_connected_branch_latches_once_and_queues_new_connection_request() {
        let tx = Arc::new(Mutex::new(Vec::new()));
        let mut h = handler(&tx, false, ConnectionState::Connected, 0);
        h.tick();
        assert!(h.latched);
        assert_eq!(h.event_queue.borrow().len(), 1);
        h.tick();
        assert_eq!(h.event_queue.borrow().len(), 1, "闩锁 ⇒ 不重复入队");
        {
            let mut q = h.event_queue.borrow_mut();
            assert_eq!(q.drain_tags(), vec![Event::NewConnectionRequest]);
        }
    }

    /// 0x45a030。失败只触发一次，即使下一个 tick 之前已切回 Setup。
    #[test]
    fn tick_failed_branch_sets_game_state_once() {
        let tx = Arc::new(Mutex::new(Vec::new()));
        let mut h = handler(&tx, false, ConnectionState::Failed, 0);
        let (container, host) = ModuleContainerRemoteHost::with_default_modules();
        h.modules = Rc::downgrade(&container);
        let gsm = host.game_state_manager();
        h.tick();
        assert!(h.latched);
        assert_eq!(gsm.borrow().game_state(), GameState::Disconnected);
        gsm.borrow_mut().set_state(GameState::Setup);
        h.tick();
        assert_eq!(gsm.borrow().game_state(), GameState::Setup);
        assert_eq!(h.event_queue.borrow().len(), 0);
    }

    /// `0x45a0dc call 0x3d86a0` 的读循环：完整帧 ⇒ 派发并继续；
    /// `0x8000…4a`（Ok(None)）⇒ 退出（`0x459f46` 那条 `cmp al,2` 无关，见 tick）。
    #[test]
    fn tick_read_loop_dispatches_frames_until_pending() {
        let tx = Arc::new(Mutex::new(Vec::new()));
        let mut h = handler(&tx, false, ConnectionState::Connected, 0);
        h.latched = true; // 只看读循环（闩锁已在别的测试里覆盖）
        // 两整帧 + 一个只有**头**的残帧（帧层会把残帧判成 Pending）
        let mut rx = Vec::new();
        for payload in [br#"{"NewConnection":{"connection_id":1}}"#, br#"{"NewConnection":{"connection_id":2}}"#] {
            rx.extend_from_slice(&(payload.len() as u16).to_be_bytes());
            rx.extend_from_slice(payload);
        }
        rx.extend_from_slice(&(9u16).to_be_bytes()); // 头到了、身子没到 ⇒ Pending
        {
            let mut slot = h.tcp_stream.lock().unwrap();
            slot.as_mut().unwrap().rx = rx;
        }
        h.tick();
        let mut q = h.event_queue.borrow_mut();
        for expected in [1, 2] {
            assert!(
                matches!(q.get_event(), Some(GraphwarEvent::ConnectedToServer(ge::ConnectedToServerEvent { connection_id })) if connection_id == expected)
            );
        }
        assert!(q.get_event().is_none());
    }
