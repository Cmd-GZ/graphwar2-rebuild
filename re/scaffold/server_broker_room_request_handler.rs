//! Windows 2.0.60 目录服务的浏览端处理器。地址为 DLL RVA。
//! 只由显式构造的宿主使用，常规客户端不启动目录服务。
//! `tools/windows_broker_oracle.py` 以脚本化 TCP 流驱动原版方法。

use super::server_broker_request_connection::ServerBrokerRequestConnectionServer;
use crate::graphwar_event::{GraphwarEvent, VersionInfoEvent};
use crate::graphwar_id_maker::GraphwarIdMaker;
use crate::graphwar_server_connection_handler::{ServerListener, ServerStream};
use crate::graphwar_stream_buffer::GraphwarStreamBuffer;
use crate::server_broker_request_connection::MSG_NONBLOCKING;
use std::collections::HashMap;
use std::io;
use std::net::{Ipv6Addr, TcpListener};
use std::time::Instant;

/// 〔观测〕0x1ac03e..0x1ac05f。两个表独立增长，版本表只记录已收到版本的连接。
#[repr(C)]
pub struct ServerBrokerRoomRequestHandler<L: ServerListener = TcpListener> {
    listener: L,
    pub connections: HashMap<u32, ServerBrokerRequestConnectionServer<L::Stream>>,
    pub versions: HashMap<u32, VersionInfoEvent>,
    pub port: u16,
}

impl ServerBrokerRoomRequestHandler {
    /// 0x1abf30，保留请求的端口号。绑定失败直接返回。
    pub fn new(port: u16) -> io::Result<Self> {
        let listener = TcpListener::bind((Ipv6Addr::UNSPECIFIED, port))?;
        Ok(Self::from_listener(listener, port))
    }
}

fn log(line: u32, msg: std::fmt::Arguments<'_>) {
    println!(
        "[{}] src/server_broker_room_request_handler.rs:{line} - {msg}",
        chrono::Utc::now()
    );
}

impl<L: ServerListener> ServerBrokerRoomRequestHandler<L> {
    /// 分离监听器以复用内存流对拍。0x1abfd0 在初始化两张表之前设非阻塞。
    pub fn from_listener(listener: L, port: u16) -> Self {
        listener.set_nonblocking(true).expect(MSG_NONBLOCKING);
        Self {
            listener,
            connections: HashMap::new(),
            versions: HashMap::new(),
            port,
        }
    }

    /// 0x1ab660。在一次调用中接收所有当前就绪的连接，按接收顺序返回新 ID。
    pub fn accept_connections(&mut self) -> Vec<u32> {
        let mut accepted = Vec::new();
        loop {
            let (stream, addr) = match self.listener.accept() {
                Ok(pair) => pair,
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => break,
                Err(e) => panic!("IO error: {e}"),
            };
            log(72, format_args!("New connection from {addr}."));
            // 0x1ab7b8 指向 GraphwarIdMaker::get_unique_id::CURRENT_ID。
            let id = GraphwarIdMaker::get_unique_id();
            stream.set_nonblocking(true).expect(MSG_NONBLOCKING);
            self.connections.insert(
                id,
                ServerBrokerRequestConnectionServer {
                    peer_addr: addr,
                    buffer: GraphwarStreamBuffer::new(stream),
                    connected_at: Instant::now(),
                },
            );
            accepted.push(id);
        }
        accepted
    }

    /// 0x1ac120 → 0xf95d0。每条连接每轮至多一条事件，只有版本信息会更新表。
    pub fn process(&mut self) {
        self.connections
            .retain(|id, connection| match connection.read_event() {
                Some(event) => {
                    if let Some(GraphwarEvent::VersionInfo(version)) = event {
                        self.versions.insert(*id, version);
                    }
                    true
                }
                None => {
                    log(
                        90,
                        format_args!("Connection from {} removed.", connection.peer_addr),
                    );
                    self.versions.remove(id);
                    false
                }
            });
    }

    /// 0x1ab650 → 0xf9080。发送也遍历尚未上报版本的连接。
    pub fn send_event(&mut self, event: &GraphwarEvent) {
        self.connections.retain(|id, connection| {
            if connection.send_event(event).is_ok() {
                return true;
            }
            log(
                109,
                format_args!("Connection from {} removed.", connection.peer_addr),
            );
            self.versions.remove(id);
            false
        });
    }

    /// 0x1abc80。未知 ID 无动作，发送失败同时移除该 ID 的两份记录。
    pub fn send_event_to_connection(&mut self, id: u32, event: &GraphwarEvent) {
        if let Some(connection) = self.connections.get_mut(&id) {
            if connection.send_event(event).is_err() {
                log(
                    125,
                    format_args!("Connection from {} removed.", connection.peer_addr),
                );
                self.connections.remove(&id);
                self.versions.remove(&id);
            }
        }
    }

    /// 0x1ab9a0。只按 system 分组。0x1abb7c 使用 32 位计数。
    pub fn get_clients_systems(&self) -> HashMap<String, u32> {
        let mut systems = HashMap::new();
        for version in self.versions.values() {
            *systems.entry(version.system.clone()).or_default() += 1;
        }
        systems
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    #[cfg(all(windows, target_pointer_width = "64"))]
    fn inline_pe_slots_and_bucket_strides() {
        use std::mem::{offset_of, size_of};
        type Handler = ServerBrokerRoomRequestHandler;
        type Connection = ServerBrokerRequestConnectionServer;
        assert_eq!(offset_of!(Handler, listener), 0);
        assert_eq!(offset_of!(Handler, connections), 8);
        assert_eq!(offset_of!(Handler, versions), 56);
        assert_eq!(offset_of!(Handler, port), 104);
        assert_eq!(size_of::<Handler>(), 112);
        assert_eq!(offset_of!(Connection, peer_addr), 0);
        assert_eq!(offset_of!(Connection, buffer), 32);
        assert_eq!(offset_of!(Connection, connected_at), 40);
        assert_eq!(size_of::<(u32, Connection)>(), 64);
        assert_eq!(size_of::<(u32, VersionInfoEvent)>(), 56);
        assert_eq!(size_of::<(String, u32)>(), 32);
    }
}
