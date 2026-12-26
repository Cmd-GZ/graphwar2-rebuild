//! Linux and Android machine-code traces in tools/logger_oracle.py.
//! Use a real local socket for the reconstructed tiny_http responses.
use gw2_rebuild::graphwar_logger::GraphwarLogger;
#[path = "support/root_model.rs"]
pub mod graphwar_root_node;
use graphwar_root_node::{
    CommandBusHost, RootControlState, Screen,
};
use serde_json::{json, Value};
use std::net::Ipv4Addr;

#[path = "support/loopback_http.rs"]
mod loopback_http;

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
    loopback_http::exchange(log.local_addr().port(), url, || log.process())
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

use graphwar_root_node as buttons;
#[path = "../scaffold/button_model.rs"]
mod button_model;
use button_model::{process_button_pressed, ModelHooks};

impl ModelHooks for button_model::Model<'_, ButtonHost> {}

impl CommandBusHost for button_model::Model<'_, ButtonHost> {
    button_model::model_fields!();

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
