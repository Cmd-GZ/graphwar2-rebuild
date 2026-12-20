//! Exercise the ordinary worker with its queue already full at the first idle poll.
use gw2_rebuild::graphwar_game_server::{game_server_thread, RxTxData, ServerThreadChannels};
use std::net::TcpListener;
use std::sync::{mpsc, Arc, Mutex};

#[test]
fn worker_consumes_one_batch_and_reports_one_port() {
    let commands = [
        "unknown",
        "name_最初",
        "reset_modes",
        "level_0",
        "stop",
        "name_after",
        "tail",
    ];
    for occupied in [true, false] {
        let guard = occupied.then(|| TcpListener::bind("[::]:0").unwrap());
        let requested_port = guard.as_ref().map(|s| s.local_addr().unwrap().port());
        let (to_server, inbound) = mpsc::channel();
        let (outbound, from_server) = mpsc::channel();
        let (port_tx, port_rx) = mpsc::channel();
        let room_info = Arc::new(Mutex::new(Default::default()));
        let room_state = Arc::new(Mutex::new(false));
        for cmd in commands {
            to_server.send(RxTxData::from(cmd)).unwrap();
        }
        let channels = ServerThreadChannels {
            port_tx,
            inbound,
            outbound,
            room_info: room_info.clone(),
            room_state: room_state.clone(),
            requested_port,
            check_single_connection: false,
        };
        game_server_thread(channels);
        let result = port_rx.recv().unwrap();
        if occupied {
            assert!(result.is_err());
            assert!(!*room_state.lock().unwrap());
        } else {
            let info = room_info.lock().unwrap();
            assert!(*room_state.lock().unwrap());
            assert_eq!(info.room_name, "after");
            assert_eq!(result.unwrap(), info.address.port());
            assert_ne!(info.address.port(), 0);
        }
        assert!(port_rx.recv().is_err());
        assert!(from_server.recv().is_err());
    }
}
