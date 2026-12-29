//! 原版字节与传输调用顺序来自 tools/stream_buffer_oracle.py --check --history。
//! 这里用 Read/Write 的默认读满和写满循环，检查每一步的请求长度、消费与返回。

use gw2_rebuild::_scaffold::re_meta::graphwar_stream_buffer::{
    CUSTOM_ERROR_KIND, TAG_ERR, TAG_OK_NONE,
};
use gw2_rebuild::graphwar_event::GraphwarEvent;
use gw2_rebuild::graphwar_stream_buffer::*;
use serde_json::{json, Value};
use std::collections::VecDeque;
use std::io::{self, ErrorKind, Read, Write};

#[derive(Default)]
struct Stream {
    input: VecDeque<u8>,
    output: Vec<u8>,
    plan: VecDeque<Value>,
    steps: Vec<Value>,
}

impl Stream {
    fn amount(&mut self, op: &str, requested: usize) -> io::Result<usize> {
        let limit = self.plan.pop_front().unwrap_or(json!(requested));
        if let Some(code) = limit.as_str() {
            self.steps.push(json!([op, requested, code]));
            return Err(match code {
                "WouldBlock" => ErrorKind::WouldBlock,
                "Interrupted" => ErrorKind::Interrupted,
                "ConnectionReset" => ErrorKind::ConnectionReset,
                _ => panic!("unknown test error {code}"),
            }
            .into());
        }
        let mut n = requested.min(limit.as_u64().unwrap() as usize);
        if op != "write" {
            n = n.min(self.input.len());
        }
        self.steps.push(json!([op, requested, n]));
        Ok(n)
    }
}

impl PeekRead for Stream {
    fn peek(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        let n = self.amount("peek", buf.len())?;
        buf[..n].copy_from_slice(&self.input.make_contiguous()[..n]);
        Ok(n)
    }

    fn read_exact(&mut self, buf: &mut [u8]) -> io::Result<()> {
        Read::read_exact(self, buf)
    }
}

impl Read for Stream {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        let n = self.amount("read", buf.len())?;
        buf[..n].copy_from_slice(&self.input.make_contiguous()[..n]);
        self.input.drain(..n);
        Ok(n)
    }
}

impl Write for Stream {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        let n = self.amount("write", buf.len())?;
        self.output.extend_from_slice(&buf[..n]);
        Ok(n)
    }

    fn flush(&mut self) -> io::Result<()> {
        panic!("unexpected flush")
    }
}

fn frame(payload: &[u8]) -> Vec<u8> {
    let mut data = u16::try_from(payload.len()).unwrap().to_be_bytes().to_vec();
    data.extend_from_slice(payload);
    data
}

fn input(row: &Value, read: bool) -> Vec<u8> {
    if let Some(hex) = row["hex"].as_str() {
        return (0..hex.len())
            .step_by(2)
            .map(|i| u8::from_str_radix(&hex[i..i + 2], 16).unwrap())
            .collect();
    }
    let n = row["payload_len"].as_u64().unwrap() as usize;
    let blank = r#"{"VersionInfo":{"version":"","system":""}}"#;
    let body = blank.replacen(r#""""#, &format!("\"{}\"", "a".repeat(n - blank.len())), 1);
    assert_eq!(body.len(), n);
    if read {
        frame(body.as_bytes())
    } else {
        body.into_bytes()
    }
}

fn error(err: io::Error) -> String {
    if err.kind() == ErrorKind::Other {
        format!("Other: {err}")
    } else {
        format!("{:?}", err.kind())
    }
}

#[test]
fn native_io_boundaries_and_failure_schedules() {
    let mut cases = [0, 0];
    for line in include_str!("../fixtures/stream_buffer_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let read = row["direction"] == "read";
        let data = input(&row, read);
        let mut stream = Stream {
            plan: serde_json::from_value(row["plan"].clone()).unwrap(),
            ..Default::default()
        };
        let status = if read {
            cases[0] += 1;
            stream.input = data.clone().into();
            let result = GraphwarStreamBuffer::read_event(&mut stream);
            let consumed = data.len() - stream.input.len();
            assert_eq!(row["bytes"], consumed, "{line}");
            assert_eq!(stream.input.make_contiguous(), &data[consumed..]);
            match result {
                Err(e) => error(e),
                Ok(None) => "None".into(),
                Ok(Some(event)) => {
                    assert_eq!(event.serialize().unwrap(), data[2..consumed]);
                    "Some".into()
                }
            }
        } else {
            cases[1] += 1;
            let event = GraphwarEvent::deserialize(&data).unwrap();
            let result = GraphwarStreamBuffer::write_event(&mut stream, &event);
            assert_eq!(row["bytes"], stream.output.len(), "{line}");
            if !stream.output.is_empty() {
                assert_eq!(stream.output, frame(&data)[..stream.output.len()]);
            }
            result.map_or_else(error, |()| "Ok".into())
        };
        assert_eq!(row["status"], status, "{line}");
        assert_eq!(row["steps"], Value::Array(stream.steps), "{line}");
        assert!(stream.plan.is_empty());
    }
    assert_eq!(cases, [64, 21]);
}

#[test]
fn native_payloads_leave_the_next_frame_in_place() {
    let mut count = 0;
    for line in include_str!("../fixtures/event_layout_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let packet = frame(row["event"].as_str().unwrap().as_bytes());
        let wire = packet.repeat(2);
        let mut buf = wire.as_slice();
        let event = GraphwarStreamBuffer::read_event(&mut buf).unwrap().unwrap();
        assert_eq!(row["tag"], event.wire_tag());
        assert_eq!(buf, packet);
        let mut out = Vec::new();
        GraphwarStreamBuffer::write_event(&mut out, &event).unwrap();
        assert_eq!(out, packet);
        count += 1;
    }
    assert_eq!(count, 74);
}

#[test]
fn handshake_matches_captured_bytes() {
    let event = GraphwarEvent::make_new_connection_request_event();
    let mut out = Vec::new();
    GraphwarStreamBuffer::write_event(&mut out, &event).unwrap();
    assert_eq!(&out[..2], &[0, 0x45]);
    assert_eq!(
        &out[2..],
        br#"{"NewConnectionRequest":{"major_version":"2.0","minor_version":"60"}}"#
    );
    assert_eq!(decode_len([1, 2]), 0x0102);
    assert_eq!(encode_len(0x0102), Some([1, 2]));
    assert_eq!(encode_len(65536), None);
}

#[test]
fn original_constants() {
    assert_eq!(TAG_OK_NONE, 0x8000_0000_0000_004a);
    assert_eq!(TAG_ERR, TAG_OK_NONE + 1);
    assert_eq!(CUSTOM_ERROR_KIND, 0x28);
    assert_eq!(MSG_CONNECTION_LOST, "Connection Lost");
    assert_eq!(MSG_TOO_LARGE, "Message too large");
    assert_eq!(MSG_SERIALIZE_FAILED, "Failed to serialize event.");
    assert_eq!(MSG_WRITE_FAILED, "Failed to write to tcp_stream.");
    assert_eq!(
        MSG_WRITE_TOO_LONG,
        "Failed to write to tcp_stream. Message too long."
    );
    assert_eq!(MAX_FRAME_PAYLOAD, u16::MAX as usize);
    assert_eq!(MAX_MESSAGE_LEN, 4096);
}
