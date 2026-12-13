//! `ServerBrokerRequestConnectionClient` 是全局房间目录的 TCP 客户端。
//!
//! **观测**。Android 唯一独立方法 `process`（`0x3ea0cc`）由处理器 `0x48a150` 调用，
//! Linux 对应 `0x4589e1 → 0x3e5a80`。`tools/broker_events_oracle.py` 从 Linux
//! 处理器进入，保留原版帧读取、反序列化、事件循环、哈希表读写和断线清表。
//!
//! * `0x3e5ab3` 对接收者加 `0x30`，把这一处传给 `GraphwarStreamBuffer::read_event`。
//! * `0x3e5ae0..0x3e5b2d` 追加 72 字节事件。`0x3e5bba` 把栈内的 Vec 移入返回区，
//!   Android `0x3ea1d8..0x3ea1e4` 同形。调用方比较容量和 `1 << 63` 来判空。
//! * `0x3e5bae` / `0x3ea1c8` 对 WouldBlock 单独处理。其它读错误丢弃本批，
//!   调用方再锁一次并取走连接。返回类型 `Option<Vec<GraphwarEvent>>` 为**推断**。
//!
//! 构造在处理器线程体内。Linux `0x437e34..0x437feb`、Android `0x48e404..0x48e538`
//! 设非阻塞、取时间、写版本帧、安装连接。`tools/broker_lifetime_oracle.py`
//! 核对了地址原样存入 Arc 分配块 `+40`、fd 存入 `+72`，客户端本体始于 `+24`。
//! Linux 版本首帧另由 `tools/broker_cli_probe.py` 采集。

use std::io;
use std::net::{SocketAddr, TcpStream};
use std::time::{Duration, Instant};

use crate::graphwar_event::GraphwarEvent;
use crate::graphwar_stream_buffer::{GraphwarStreamBuffer, PeekRead, ReadError, WriteError};

/// Broker TCP 连接超时（秒）。
///
/// 档位：**逐位**（Linux 与 Android arm64 2.0.60 `GraphwarServerBrokerHandler::start` 线程体
/// 均向 `TcpStream::connect_timeout` 传入 60 秒）。
pub const CONNECT_TIMEOUT_SECS: u64 = 60;

/// 模块路径（`.symtab` 的 mangled 前缀），用于交叉查证。
///
/// 档位：**观测**（arm64 `_ZN12graphwarrust32server_broker_request_connection…`）。
pub const MODULE_PATH: &str = "graphwarrust::server_broker_request_connection";

/// 类型名。档位：**观测**（同上）。
pub const TYPE_NAME: &str = "ServerBrokerRequestConnectionClient";

/// 本模块唯一的函数名与其 arm64 地址 / 字节数。档位：**观测**（`.symtab`）。
pub const PROCESS_ARM64: u64 = 0x3ea0cc;
/// `process` 的 arm64 字节数。
pub const PROCESS_ARM64_SIZE: usize = 688;
/// `process` 的 x86 地址。档位：**观测**（Linux `0x4589e1` 与 Android `0x48a150` 同源调用）。
pub const PROCESS_X86: u64 = 0x3e5a80;
/// `process` 的 x86 对齐跨度（实际 FDE 到 `0x3e5dad`，813 字节）。
pub const PROCESS_X86_SIZE: usize = 816;

/// `set_nonblocking` 失败时的消息，23 字节。档位：**逐位**（x86 `.rodata 0x1bfa0a`）。
pub const MSG_NONBLOCKING: &str = "Cannot set non-blocking";

/// 连接用的 `Location`：本模块里唯一被引用的一条（`src 0` 个锚即由此而来）。
///
/// 档位：**观测**（arm64 `.data.rel.ro` 槽 `0x84e588`，被 `0x48e130` 引用）。
pub const LOC_CONNECT: (&str, u32, u32) = ("src/server_broker_request_connection.rs", 66, 42);

/// 时间、地址和帧层在 Linux / Android 64 位客户端中的偏移为 0、16、48。
/// 泛型只用于向同一个读循环喂入可控的非阻塞字节流。
#[repr(C)]
#[derive(Debug)]
pub struct ServerBrokerRequestConnectionClient<S = TcpStream> {
    pub connected_at: Instant,
    pub peer_addr: SocketAddr,
    pub buffer: GraphwarStreamBuffer<S>,
}

impl ServerBrokerRequestConnectionClient {
    /// 跨版本函数表的 new 对应 Linux 0x437ce0 中内联的建连段。
    /// 整个入口为 GraphwarServerBrokerHandler::start 的线程体。
    pub(crate) fn new(peer_addr: SocketAddr, timeout: Duration) -> io::Result<Self> {
        let stream = TcpStream::connect_timeout(&peer_addr, timeout)?;
        stream.set_nonblocking(true)?;
        Ok(Self {
            connected_at: Instant::now(),
            peer_addr,
            buffer: GraphwarStreamBuffer::new(stream),
        })
    }

    pub(crate) fn send_version_info(
        &mut self,
        version: &str,
        system: &str,
    ) -> Result<(), WriteError> {
        self.buffer
            .write_frame(version_info_frame(version, system).as_bytes())
    }
}

impl<S: PeekRead> ServerBrokerRequestConnectionClient<S> {
    /// 这一轮能读到的事件。半帧、反序列化失败或 WouldBlock 都让出当前帧。
    /// 硬错误（含 EOF）返回 None，此前取出的事件也不交给房间表。
    pub fn process(&mut self) -> Option<Vec<GraphwarEvent>> {
        let mut events = Vec::new();
        loop {
            match self.buffer.read_event() {
                Ok(Some(event)) => events.push(event),
                Ok(None) | Err(ReadError::WouldBlock) => return Some(events),
                Err(_) => return None,
            }
        }
    }
}

/// broker 连接的第一帧：`{"VersionInfo":{"version":"2.0.60","system":"linux"}}`。
///
/// **观测**。Linux 实收字节见 `tools/broker_cli_probe.py`。
pub fn version_info_frame(version: &str, system: &str) -> String {
    format!(
        "{{\"VersionInfo\":{{\"version\":{},\"system\":{}}}}}",
        crate::_scaffold::protocol::json_str(version),
        crate::_scaffold::protocol::json_str(system)
    )
}

/// 默认版本串。档位：**逐位**（`0x4693c0` 里 `mov w9,#0x2e32`=`"2."`、`mov w9,#0x3036`=`"60"`）。
pub const VERSION: &str = "2.0.60";

#[cfg(test)]
mod tests {
    use super::*;
    use crate::graphwar_stream_buffer::GraphwarStreamBuffer;

    #[test]
    #[cfg(all(target_pointer_width = "64", target_os = "linux"))]
    fn connection_offsets_match_original_worker_stores() {
        use std::mem::{offset_of, size_of};
        type Client = ServerBrokerRequestConnectionClient;
        assert_eq!(offset_of!(Client, connected_at), 0);
        assert_eq!(offset_of!(Client, peer_addr), 16);
        assert_eq!(offset_of!(Client, buffer), 48);
        assert_eq!(size_of::<Client>(), 56);
        assert_eq!(size_of::<Option<Client>>(), 56);
        assert_eq!(size_of::<std::sync::Mutex<Option<Client>>>(), 64);
    }

    #[test]
    fn version_info_frame_is_the_observed_one() {
        assert_eq!(
            version_info_frame("2.0.60", "linux"),
            "{\"VersionInfo\":{\"version\":\"2.0.60\",\"system\":\"linux\"}}"
        );
        assert_eq!(VERSION, "2.0.60");
        // 帧层加上去就是线上字节：两字节大端长度
        let f = version_info_frame(VERSION, "linux");
        let mut w = Vec::new();
        GraphwarStreamBuffer::new(&mut w)
            .write_frame(f.as_bytes())
            .unwrap();
        assert_eq!(
            u16::from_be_bytes([w[0], w[1]]) as usize,
            f.len(),
            "长度只算负载"
        );
    }

    #[test]
    fn identity_constants() {
        assert_eq!(
            MODULE_PATH,
            "graphwarrust::server_broker_request_connection"
        );
        assert_eq!(TYPE_NAME, "ServerBrokerRequestConnectionClient");
        assert_eq!(LOC_CONNECT.0, "src/server_broker_request_connection.rs");
        assert_eq!(LOC_CONNECT.1, 66);
        assert_eq!(MSG_NONBLOCKING, "Cannot set non-blocking");
        assert_eq!(MSG_NONBLOCKING.len(), 23);
        // arm64 / x86 的尺寸比在闸内（0.61–1.19）
        let ratio = PROCESS_X86_SIZE as f64 / PROCESS_ARM64_SIZE as f64;
        assert!((0.61..=1.19).contains(&ratio), "ratio={ratio}");
    }
}
