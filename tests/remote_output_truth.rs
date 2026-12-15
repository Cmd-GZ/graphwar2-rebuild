//! Compare with the original Linux stdout arguments, including Option<String> Debug.
#[path = "support/event_sample.rs"]
mod event_sample;
use event_sample::event_sample;

use gw2_rebuild::events::{Event, ALL_VARIANTS};
use gw2_rebuild::graphwar_event::{self as ge, GraphwarEvent};
use gw2_rebuild::graphwar_remote_event_handler::{
    ClientRemoteLog, ModuleContainerRemoteHost, ModuleContainerClientRemoteHost,
    ServerRemoteLog,
};
use serde::Deserialize;
use std::cell::RefCell;

#[derive(Deserialize)]
struct Row {
    upstream: bool,
    tag: usize,
    reason: Option<String>,
    line: String,
}

#[test]
fn remote_prints_preserve_tag_niches_and_optional_reason() {
    const UTC: &str = "2026-01-01 00:00:00.123 UTC";
    thread_local! {
        static LAST: RefCell<Option<String>> = const { RefCell::new(None) };
    }
    let (_modules, host) = ModuleContainerRemoteHost::with_default_modules();
    let mut host = host.with_diagnostic_output(|line| {
        LAST.with(|last| assert!(last.replace(Some(line.to_owned())).is_none()));
    });
    let (_server, mut requests) = ModuleContainerClientRemoteHost::with_default_modules();
    let mut counts = [0; 3];
    for row in include_str!("../fixtures/remote_output_truth.jsonl").lines() {
        let Row { upstream, tag, reason, line } = serde_json::from_str(row).unwrap();
        let event = ALL_VARIANTS[tag];
        assert_eq!(usize::from(event.wire_tag()), tag);
        if upstream {
            let log = ClientRemoteLog::UnhandledEvent { event };
            assert_eq!(format!("{}\n", log.format_line(UTC)), line);
            requests.dispatch_graphwar_event(10, event_sample(event.wire_tag()));
            assert_eq!(requests.diagnostics.pop(), Some(log));
            counts[0] += 1;
            continue;
        }
        let (expected, input) = if event == Event::ConnectionRemoved {
            counts[1] += 1;
            let log = ServerRemoteLog::ConnectionRemoved(reason.as_deref());
            (
                log.format_line(UTC),
                GraphwarEvent::ConnectionRemoved(ge::ConnectionRemovedEvent { connection_id: 10, reason }),
            )
        } else {
            counts[2] += 1;
            let log = ServerRemoteLog::UnhandledEvent(event);
            (log.format_line(UTC), event_sample(event.wire_tag()))
        };
        assert_eq!(format!("{expected}\n"), line);
        host.dispatch_graphwar_event(input);
        let actual = LAST.with(|last| last.take().expect("downstream diagnostic"));
        assert_eq!(actual.split_once("] ").unwrap().1, expected.split_once("] ").unwrap().1);
    }
    assert!(requests.diagnostics.is_empty());
    assert!(requests.stream_tick_replies.is_empty());
    assert!(requests.pushed_client_events.is_empty());
    assert_eq!(counts, [52, 7, 36]);
    assert!(host.connection_removed_logs.is_empty() && host.unhandled_events.is_empty());
}
