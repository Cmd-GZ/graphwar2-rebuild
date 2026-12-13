//! Drive the same-frame publication sequence through real loopback UDP.
use gw2_rebuild::graphwar_backend::{BackendProcessHost, GraphwarBackend, ProcessStep};
use gw2_rebuild::graphwar_game_client::GraphwarGameClient;
use gw2_rebuild::graphwar_game_server::GraphwarGameServer;
use gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager;
use gw2_rebuild::graphwar_mode_manager::{AxisMode, FunctionMode, GraphwarModeManager, TimeMode};
use gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager;
use gw2_rebuild::graphwar_replay_player::GraphwarReplayPlayer;
use gw2_rebuild::graphwar_turn_manager::{TurnManager, TurnMode};
use gw2_rebuild::turnstate::GameState;
use std::{
    net::UdpSocket,
    time::{Duration, Instant},
};

#[derive(serde::Deserialize)]
struct Frame {
    client: bool,
    server: bool,
    update: (u8, String, u32, u8, u8, usize, usize, usize),
    port: Option<u16>,
    steps: Vec<String>,
    packet: Option<String>,
}

impl BackendProcessHost for Frame {
    fn process_replay_player(&mut self, _: &mut GraphwarReplayPlayer, _: &mut GraphwarGameClient) {
        unreachable!()
    }
    fn process_game_client(&mut self, core: &mut GraphwarGameClient) {
        let (state, name, count, lock, time, axis, function, turn) = &self.update;
        let modules = core.modules.borrow();
        let gsm = modules.get_module::<GraphwarGameStateManager>().unwrap();
        let mut gsm = gsm.borrow_mut();
        gsm.state = match state {
            1 => GameState::Setup,
            2 => GameState::WaitingForFunctions,
            _ => unreachable!(),
        };
        gsm.game_name = name.clone();
        gsm.lock = *lock != 0;
        let modes = modules.get_module::<GraphwarModeManager>().unwrap();
        let mut modes = modes.borrow_mut();
        modes.axis_mode = [
            AxisMode::NoAxis,
            AxisMode::OnlyMain,
            AxisMode::EveryFive,
            AxisMode::EveryUnit,
        ][*axis];
        modes.function_mode =
            [FunctionMode::NormalFunction, FunctionMode::DiffEqFunction][*function];
        modes.time_mode = TimeMode::from_u8(*time).unwrap();
        modules
            .get_module::<TurnManager>()
            .unwrap()
            .borrow_mut()
            .set_turn_mode([TurnMode::SequentialTurns, TurnMode::SimultaneousTurns][*turn]);
        let players = modules.get_module::<GraphwarPlayerManager>().unwrap();
        for id in 1..=*count {
            players.borrow_mut().add_player(id, 1);
        }
    }
}

#[test]
fn backend_publishes_post_process_modules_before_lan_send() {
    let mut backend = GraphwarBackend::new();
    let receiver = UdpSocket::bind("[::1]:0").unwrap();
    receiver
        .set_read_timeout(Some(Duration::from_secs(1)))
        .unwrap();
    let source = backend
        .start_lan_broadcaster_live_with_addrs(
            "[::1]:0".parse().unwrap(),
            receiver.local_addr().unwrap(),
        )
        .unwrap();
    let start = Instant::now();
    for (i, line) in include_str!("../fixtures/backend_lan_truth.jsonl")
        .lines()
        .enumerate()
    {
        let mut frame: Frame = serde_json::from_str(line).unwrap();
        backend.client = frame
            .client
            .then(|| GraphwarGameClient::new(None, None, || None));
        backend.server = frame.server.then(|| {
            let mut server = GraphwarGameServer::new(None, false);
            let (tx, rx) = std::sync::mpsc::channel();
            if let Some(port) = frame.port {
                tx.send(Ok(port)).unwrap();
            }
            server.port_rx = Some(rx);
            server
        });
        let before = backend.live_lan_broadcasts_sent();
        let steps = backend.process_at(&mut frame, start + Duration::from_secs((i as u64 + 1) * 2));
        let read_port = backend.server.as_ref().is_some_and(|s| s.port_rx.is_none());
        assert_eq!(
            read_port,
            frame.steps.iter().any(|s| s == "port"),
            "port guard at frame {i}"
        );
        let mut observed = Vec::new();
        for step in steps {
            observed.push(match step {
                ProcessStep::GameClient => "client",
                ProcessStep::LanRoomInfo => "set",
                ProcessStep::LanBroadcaster => "recv",
                _ => panic!("unexpected {step:?}"),
            });
        }
        if backend.live_lan_broadcasts_sent() > before {
            observed.push("send");
        }
        assert_eq!(
            observed,
            frame
                .steps
                .iter()
                .filter(|s| *s != "port")
                .collect::<Vec<_>>(),
            "frame {i}"
        );
        if let Some(want) = frame.packet {
            let mut buffer = [0u8; 1000];
            let (n, from) = receiver.recv_from(&mut buffer).unwrap();
            assert_eq!(source, from);
            assert_eq!(&buffer[..n], want.as_bytes(), "frame {i}");
        }
    }
}
