//! Linux and Android machine-code traces in tools/logger_oracle.py.
//! Use a real local socket for the reconstructed tiny_http responses.
use gw2_rebuild::graphwar_logger::GraphwarLogger;
use gw2_rebuild::graphwar_root_node::{
    process_button_pressed, CommandBusHost, RootControlState, Screen,
};
use serde_json::{json, Value};
use std::io::{Read, Write};
use std::net::{Ipv4Addr, TcpStream};
use std::time::{Duration, Instant};

fn rows(kind: &str) -> impl Iterator<Item = Value> + '_ {
    include_str!("../fixtures/logger_truth.jsonl")
        .lines()
        .map(|line| serde_json::from_str::<Value>(line).unwrap())
        .filter(move |r| r["kind"] == kind)
}

#[test]
fn busy_port_selects_another_listener() {
    let a = GraphwarLogger::new(0);
    let port = a.local_addr().port();
    assert_ne!(port, 0);
    let b = GraphwarLogger::new(port);
    assert_eq!(a.local_addr().ip(), Ipv4Addr::UNSPECIFIED);
    assert_eq!(b.local_addr().ip(), Ipv4Addr::UNSPECIFIED);
    assert_ne!(b.local_addr().port(), port);
    let nominal = rows("new")
        .find(|r| r["port"] == 46868 && r["busy"] == true)
        .unwrap();
    assert_eq!(nominal["addresses"], json!(["0.0.0.0:46868", "0.0.0.0:0"]));
}

fn exchange(log: &mut GraphwarLogger, url: &str) -> Value {
    let mut peer = TcpStream::connect((Ipv4Addr::LOCALHOST, log.local_addr().port())).unwrap();
    write!(
        peer,
        "GET {url} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"
    )
    .unwrap();
    peer.set_nonblocking(true).unwrap();
    let deadline = Instant::now() + Duration::from_secs(5);
    let mut data = Vec::new();
    loop {
        assert!(Instant::now() < deadline, "no response for {url}");
        log.process();
        let mut buf = [0u8; 1024];
        match peer.read(&mut buf) {
            Ok(0) => break,
            Ok(n) => data.extend_from_slice(&buf[..n]),
            Err(err) if err.kind() == std::io::ErrorKind::WouldBlock => {
                std::thread::sleep(Duration::from_millis(1));
            }
            Err(err) => panic!("{err}"),
        }
    }
    let text = std::str::from_utf8(&data).unwrap();
    let (head, body) = text.split_once("\r\n\r\n").unwrap();
    let status: u16 = head.split_whitespace().nth(1).unwrap().parse().unwrap();
    let mime = head
        .lines()
        .find_map(|line| line.strip_prefix("Content-Type: "));
    json!([status, mime, body])
}

#[test]
fn responses_are_full_snapshots_including_empty_and_multiline_entries() {
    let mut logger = GraphwarLogger::new(0);
    for row in rows("process") {
        for msg in row["append"].as_array().unwrap() {
            logger.log(msg.as_str().unwrap().to_owned());
        }
        logger.process();
        assert_eq!(json!(logger.lines()), row["kept"]);
        // Send/receive errors are injected only at the two original APIs.
        // For actual socket tests compare successful deliveries.
        if row["errors"] != 0 || row["paths"].as_array().unwrap().is_empty() {
            continue;
        }
        let answers: Vec<_> = row["paths"]
            .as_array()
            .unwrap()
            .iter()
            .map(|url| exchange(&mut logger, url.as_str().unwrap()))
            .collect();
        assert_eq!(json!(answers), row["responses"]);
        assert_eq!(json!(logger.lines()), row["kept"]);
    }
    let final_poll = rows("process").last().unwrap();
    assert_eq!(exchange(&mut logger, "/log"), final_poll["responses"][0]);
}

struct ButtonHost {
    permitted: bool,
    lines: Vec<String>,
}

impl CommandBusHost for ButtonHost {
    fn on_show_screen(&mut self, _: Screen) {}
    fn on_show_pop_up(&mut self, _: Screen) {}
    fn on_request_permissions(&mut self) -> bool {
        self.permitted
    }
    fn on_log(&mut self, line: u32, message: &str) {
        self.lines.push(format!(
            "[2025-01-01 00:00:00.456 UTC] src/graphwar_root_node.rs:{line} - {message}"
        ));
    }
}

#[test]
fn permission_waits_and_unlock_use_distinct_locations() {
    for row in rows("button") {
        let mut state = RootControlState::new();
        let mut host = ButtonHost {
            permitted: row["permitted"].as_bool().unwrap(),
            lines: Vec::new(),
        };
        process_button_pressed(&mut state, &mut host, row["command"].as_str().unwrap());
        assert_eq!(row["logs"], json!(host.lines));
        assert_eq!(row["waiting"], state.waiting_for_permissions);
    }
}
