//! 复原端用于展示目录请求错误、统计未预期事件和断线的观测项。
//! 不保存连接、房间或启动状态。每次装槽使用独立的错误接收端。

use std::sync::{Arc, OnceLock};

use crate::graphwar_server_broker_handler::{Applied, GraphwarServerBrokerHandler};

impl GraphwarServerBrokerHandler {
    /// Number of rooms currently listed in the table.
    pub fn len(&self) -> usize {
        self.rooms.len()
    }

    /// Whether the room table is empty.
    pub fn is_empty(&self) -> bool {
        self.rooms.is_empty()
    }

    /// Parse and apply a single JSON event string to the room map.
    pub fn apply_event(&mut self, text: &str) -> Option<Applied> {
        Some(self.apply(serde_json::from_str(text).ok()?))
    }

    /// Return diagnostics from a single production poll.
    pub fn process_observed(&mut self) -> BrokerTickSummary {
        let mut tick = BrokerTickSummary::default();
        self.process(&mut tick);
        tick
    }
}

/// Counters for one global room directory poll.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct BrokerTickSummary {
    pub frames_read: usize,
    pub inserted: usize,
    pub removed: usize,
    pub unexpected: usize,
    pub disconnected: bool,
}

impl BrokerTickSummary {
    pub(crate) fn record(&mut self, result: Applied) {
        match result {
            Applied::Inserted => self.inserted += 1,
            Applied::Removed => self.removed += 1,
            Applied::Unexpected => self.unexpected += 1,
            Applied::NotFound => {}
        }
    }
}

#[derive(Default)]
pub(crate) struct BrokerDiagnostics {
    pub error: Arc<OnceLock<String>>,
    pub unexpected: u64,
    pub disconnects: u64,
}

impl BrokerDiagnostics {
    pub fn observe(&mut self, tick: &BrokerTickSummary) {
        self.unexpected += tick.unexpected as u64;
        self.disconnects += u64::from(tick.disconnected);
    }
}
