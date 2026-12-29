//! 同一个连接读取循环供真实 TCP、确定性字节流及内存夹具使用。
//! Linux 直接证据见 tools/broker_events_oracle.py 和处理器的批次对拍。

use gw2_rebuild::graphwar_event::{GraphwarEvent, VersionInfoEvent};
use gw2_rebuild::graphwar_stream_buffer::GraphwarStreamBuffer;
use gw2_rebuild::_scaffold::re_meta::server_broker_request_connection::{
    LOC_CONNECT, MODULE_PATH, PROCESS_ARM64, PROCESS_ARM64_SIZE, PROCESS_X86, PROCESS_X86_SIZE,
    TYPE_NAME,
};
use gw2_rebuild::server_broker_request_connection::*;
use std::time::Instant;

fn client(bytes: &[u8]) -> ServerBrokerRequestConnectionClient<&[u8]> {
    ServerBrokerRequestConnectionClient {
        connected_at: Instant::now(),
        peer_addr: "127.0.0.1:42970".parse().unwrap(),
        stream: bytes,
    }
}

#[test]
fn one_pass_drains_valid_events_up_to_a_partial_frame() {
    let mut data = Vec::new();
    for _ in 0..3 {
        GraphwarStreamBuffer::write_event(
            &mut data,
            &GraphwarEvent::deserialize(br#"{"GameRemoved":{"game_address":"[::1]:3000"}}"#)
                .unwrap(),
        )
        .unwrap();
    }
    data.push(0);
    let mut client = client(&data);
    let events = client.process().unwrap();
    assert_eq!(events.len(), 3);
    assert!(events
        .iter()
        .all(|event| matches!(event, GraphwarEvent::GameRemoved(_))));
    assert!(client.process().unwrap().is_empty());
    assert_eq!(client.stream, &[0]);
}

#[test]
fn partial_body_is_idle_and_eof_discards_the_batch() {
    let mut data = Vec::new();
    GraphwarStreamBuffer::write_event(
        &mut data,
        &GraphwarEvent::deserialize(br#"{"GameRemoved":{"game_address":"[::1]:1"}}"#).unwrap(),
    )
    .unwrap();
    let mut partial = client(&data[..data.len() - 1]);
    assert!(partial.process().unwrap().is_empty());
    assert_eq!(partial.stream.len(), data.len() - 1);
    assert!(client(&data).process().is_none());
    assert!(client(&[]).process().is_none());
}

#[test]
fn version_info_first_frame() {
    let f = r#"{"VersionInfo":{"version":"2.0.60","system":"linux"}}"#;
    let mut w = Vec::new();
    GraphwarStreamBuffer::write_event(
        &mut w,
        &GraphwarEvent::VersionInfo(VersionInfoEvent {
            version: VERSION.to_owned(),
            system: "linux".to_owned(),
        }),
    )
    .unwrap();
    assert_eq!(u16::from_be_bytes([w[0], w[1]]) as usize, f.len());
    assert_eq!(&w[2..], f.as_bytes());
    // requested 位：没发过才发
    w.push(0);
    assert!(matches!(
        client(&w).process().unwrap()[0],
        GraphwarEvent::VersionInfo(_)
    ));
}

#[test]
fn identity() {
    assert_eq!(
        MODULE_PATH,
        "graphwarrust::server_broker_request_connection"
    );
    assert_eq!(TYPE_NAME, "ServerBrokerRequestConnectionClient");
    assert_eq!(LOC_CONNECT.0, "src/server_broker_request_connection.rs");
    assert_eq!(LOC_CONNECT.1, 66);
    assert_eq!(LOC_CONNECT.2, 42);
    assert_eq!(MSG_NONBLOCKING, "Cannot set non-blocking");
    assert_eq!(MSG_NONBLOCKING.len(), 23);
    assert_eq!(PROCESS_ARM64, 0x3ea0cc);
    assert_eq!(PROCESS_ARM64_SIZE, 688);
    assert_eq!(PROCESS_X86, 0x3e5a80);
    assert_eq!(PROCESS_X86_SIZE, 816);
    let r = PROCESS_X86_SIZE as f64 / PROCESS_ARM64_SIZE as f64;
    assert!((0.61..=1.19).contains(&r), "ratio={r}");
}
