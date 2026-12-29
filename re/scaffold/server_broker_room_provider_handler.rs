//! Windows DLL 2.0.60，目录的房间提供端监听器。与浏览者的监听器相互独立。
//! `tools/windows_providers_oracle.py` 在模拟 TCP 边界内运行四个具名入口。

use super::server_broker_provider_connection::ServerBrokerProviderConnectionServer;
use crate::graphwar_event::{GameRemovedEvent, GraphwarEvent};
use crate::graphwar_id_maker::GraphwarIdMaker;
use crate::graphwar_server_connection_handler::ServerListener;
use crate::server_broker_request_connection::MSG_NONBLOCKING;
use std::collections::HashMap;
use std::io;
use std::net::{Ipv6Addr, TcpListener};
use std::time::Instant;

#[repr(C)]
pub struct ServerBrokerRoomProviderHandler<L: ServerListener = TcpListener> {
    listener: L,
    pub connections: HashMap<u32, ServerBrokerProviderConnectionServer<L::Stream>>,
    pub port: u16,
}

impl ServerBrokerRoomProviderHandler {
    /// 0x1ac640..0x1ac718。保留请求的端口。绑定失败时返回底层错误。
    pub fn new(port: u16) -> io::Result<Self> {
        let listener = TcpListener::bind((Ipv6Addr::UNSPECIFIED, port))?;
        Ok(Self::from_listener(listener, port))
    }
}

impl<L: ServerListener> ServerBrokerRoomProviderHandler<L> {
    pub fn from_listener(listener: L, port: u16) -> Self {
        listener.set_nonblocking(true).expect(MSG_NONBLOCKING);
        Self {
            listener,
            connections: HashMap::new(),
            port,
        }
    }

    /// 0x1ac130。0x1ac2a7 与浏览端共用 CURRENT_ID，但这里不返回 ID 列表。
    pub fn accept_connections(&mut self) {
        loop {
            let (stream, addr) = match self.listener.accept() {
                Ok(pair) => pair,
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => break,
                Err(e) => panic!("IO error: {e}"),
            };
            println!(
                "[{}] src/server_broker_room_provider_handler.rs:51 - {}",
                chrono::Utc::now(),
                format!("New connection from {addr}.")
            );
            let id = GraphwarIdMaker::get_unique_id();
            self.connections
                .insert(id, ServerBrokerProviderConnectionServer::new(stream, addr));
        }
    }

    /// 0x1ac490。结果是每条连接各自表内的事件地址。保留重复房间和非 Setup 状态。
    pub fn get_full_info_events(&self) -> Vec<&GraphwarEvent> {
        self.connections
            .values()
            .flat_map(|c| c.rooms.values())
            .collect()
    }

    /// 0x1ac790 → 0xf8a90。连接死亡时对其表中每个仍在的地址生成移除事件。
    pub fn process(&mut self) -> Vec<GraphwarEvent> {
        self.process_with_clock(Instant::now)
    }

    pub fn process_with_clock(&mut self, now: impl Fn() -> Instant) -> Vec<GraphwarEvent> {
        let mut events = Vec::new();
        self.connections.retain(|_, connection| {
            if let Some(mut batch) = connection.process_with_clock(&now) {
                events.append(&mut batch);
                true
            } else {
                events.extend(connection.rooms.keys().map(|&game_address| {
                    GraphwarEvent::GameRemoved(GameRemovedEvent { game_address })
                }));
                false
            }
        });
        events
    }
}

#[cfg(test)]
mod tests {
    #[test]
    #[cfg(all(windows, target_pointer_width = "64"))]
    fn windows_handler_layout_and_borrowed_event_buckets() {
        use super::*;
        use crate::_scaffold::server_broker_provider_connection::ServerBrokerProviderConnectionClient;
        use std::mem::{offset_of, size_of};
        use std::net::SocketAddr;
        type Handler = ServerBrokerRoomProviderHandler;
        type Client = ServerBrokerProviderConnectionClient;
        type Server = ServerBrokerProviderConnectionServer;
        assert_eq!(offset_of!(Handler, connections), 8);
        assert_eq!(offset_of!(Handler, port), 56);
        assert_eq!(size_of::<Handler>(), 64);
        assert_eq!(offset_of!(Client, stream), 32);
        assert_eq!(size_of::<Client>(), 40);
        assert_eq!(offset_of!(Server, last_heartbeat), 0);
        assert_eq!(offset_of!(Server, peer_addr), 16);
        assert_eq!(offset_of!(Server, stream), 48);
        assert_eq!(offset_of!(Server, rooms), 56);
        assert_eq!(size_of::<(u32, Server)>(), 136);
        assert_eq!(size_of::<(SocketAddr, GraphwarEvent)>(), 104);
    }
}
