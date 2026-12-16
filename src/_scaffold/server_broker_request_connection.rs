//! 目录浏览连接的服务端。Windows DLL 2.0.60 具有独立的读取入口。
//! 客户端仍在 Android 同名模块中。这里遵循仓库的 Broker 服务端目录约定。

use crate::graphwar_event::GraphwarEvent;
use crate::graphwar_stream_buffer::{GraphwarStreamBuffer, PeekRead};
use std::io::{self, Write};
use std::net::{SocketAddr, TcpStream};
use std::time::Instant;

/// 〔观测〕PE 0x1ab7e0..0x1ab815 把地址、流、连接时间作为表值传给 insert。
#[repr(C)]
pub struct ServerBrokerRequestConnectionServer<S = TcpStream> {
    pub peer_addr: SocketAddr,
    pub buffer: GraphwarStreamBuffer<S>,
    pub connected_at: Instant,
}

impl<S: Write> ServerBrokerRequestConnectionServer<S> {
    /// 〔观测〕PE 0x1ab0b0 与客户端 send_event 共享入口。
    pub fn send_event(&mut self, event: &GraphwarEvent) -> io::Result<()> {
        self.buffer.write_event(event)
    }
}

impl<S: PeekRead> ServerBrokerRequestConnectionServer<S> {
    /// 〔观测〕PE 0x1ab4c0 一次只调用一次 read_event。0x1ab4fb 将 WouldBlock
    /// 折到空帧，0xf96da/0xf987e 分别检查移除与保留。嵌套 Option 是类型推断。
    pub fn read_event(&mut self) -> Option<Option<GraphwarEvent>> {
        match self.buffer.read_event() {
            Ok(event) => Some(event),
            Err(e) if e.kind() == io::ErrorKind::WouldBlock => Some(None),
            Err(e) => {
                println!(
                    "[{}] src/server_broker_request_connection.rs:47 - Failed to read tcp_stream. {e}",
                    chrono::Utc::now()
                );
                None
            }
        }
    }
}
