//! 离线示例的握手与时钟入口。实际连接交给 `GraphwarServerConnectionHandler`。
//! 固定七条报文来自一次空房间抓包，原版订阅者顺序会随散列种子变化。

pub use crate::_scaffold::offline_handshake::{on_new_connection, to_wire, RoomState};

/// Nominal rate for offline scenarios. Live steps have integer nanosecond length.
pub const TICKS_PER_SECOND: i64 = 60;

/// Estimate the tick nearest to a packet timestamp for offline scenarios.
/// Live clocks advance only after a complete step has elapsed.
pub fn tick_at(base_tick: i64, base_ms: i64, now_ms: i64) -> i64 {
    let dt = now_ms - base_ms;
    let ticks = (dt as f64) * (TICKS_PER_SECOND as f64) / 1000.0;
    base_tick + ticks.round() as i64
}

/// Format an estimated reply for offline callers. A live reply reads the room clock.
pub fn on_tick_request(base_tick: i64, base_ms: i64, now_ms: i64) -> String {
    let t = tick_at(base_tick, base_ms, now_ms);
    format!(r#"{{"TickReply":{{"current_tick":{}}}}}"#, t)
}

#[cfg(test)]
mod tick_tests {
    use super::*;

    #[test]
    fn tick_reply_matches_captured_format() {
        // 抓包里的样本形如 {"TickReply":{"current_tick":5}}
        let captured: Vec<&str> = include_str!("../fixtures/protocol_match.jsonl")
            .lines()
            .map(|l| l.trim())
            .filter(|l| l.starts_with("{\"TickReply\""))
            .collect();
        assert!(!captured.is_empty(), "夹具里应有 TickReply");
        for line in captured {
            let value: i64 = line
                .trim_start_matches(r#"{"TickReply":{"current_tick":"#)
                .trim_end_matches("}}")
                .parse()
                .expect("应能取出 current_tick");
            // 用基准值构造同样的 tick，输出必须与抓包逐字节相同
            let ours = on_tick_request(value, 0, 0);
            assert_eq!(ours, line, "TickReply 序列化与抓包不一致");
        }
    }
}
