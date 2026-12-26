//! 复原端用于展示目录请求错误、统计未预期事件和断线的观测项。
//! 不保存连接、房间或启动状态。每次装槽使用独立的错误接收端。

use std::sync::{Arc, OnceLock};

use crate::graphwar_server_broker_handler::Applied;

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
