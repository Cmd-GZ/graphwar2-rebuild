//! 〔观测〕Windows 2.0.60 目录与房间提供端之间的连接。RVA 见各入口。
//! 浏览侧连接另见 `server_broker_request_connection`。

use crate::graphwar_event::GraphwarEvent;
use crate::graphwar_server_connection_handler::ServerStream;
use crate::graphwar_stream_buffer::{GraphwarStreamBuffer, PeekRead};
use crate::server_broker_request_connection::MSG_NONBLOCKING;
use std::collections::HashMap;
use std::io::{self, Write};
use std::net::{IpAddr, SocketAddr, TcpStream};
use std::time::{Duration, Instant};

#[repr(C)]
pub struct ServerBrokerProviderConnectionClient<S = TcpStream> {
    pub peer_addr: SocketAddr,
    pub stream: S,
}

impl<S: ServerStream> ServerBrokerProviderConnectionClient<S> {
    /// 0x19e850..0x19e890。房间提供端的发送对象只包含地址和流。
    pub fn new(stream: S, peer_addr: SocketAddr) -> Self {
        stream.set_nonblocking(true).expect(MSG_NONBLOCKING);
        Self {
            peer_addr,
            stream,
        }
    }
}

impl<S: Write> ServerBrokerProviderConnectionClient<S> {
    /// 0x19e840 → 0xe7c40。
    pub fn send_event(&mut self, event: &GraphwarEvent) -> io::Result<()> {
        GraphwarStreamBuffer::write_event(&mut self.stream, event)
    }
}

/// 0x19ea14..0x19ea51。每条提供端连接各有一张表，完整列表直接借用其中的事件。
#[repr(C)]
pub struct ServerBrokerProviderConnectionServer<S = TcpStream> {
    pub last_heartbeat: Instant,
    pub peer_addr: SocketAddr,
    pub stream: S,
    pub rooms: HashMap<SocketAddr, GraphwarEvent>,
    local_ip: IpAddr,
}

impl<S: ServerStream> ServerBrokerProviderConnectionServer<S> {
    /// 0x19e8f0。只把 IPv4 映射地址转回 IPv4，保留普通 IPv6 和原端口。
    pub fn new(stream: S, mut peer_addr: SocketAddr) -> Self {
        stream.set_nonblocking(true).expect(MSG_NONBLOCKING);
        if let SocketAddr::V6(v6) = peer_addr {
            if let Some(v4) = v6.ip().to_ipv4_mapped() {
                peer_addr = SocketAddr::new(v4.into(), v6.port());
            }
        }
        Self {
            peer_addr,
            stream,
            rooms: HashMap::new(),
            last_heartbeat: Instant::now(),
            local_ip: "::1".parse().unwrap(),
        }
    }
}

impl<S: PeekRead> ServerBrokerProviderConnectionServer<S> {
    /// 0x19eb20。硬错误或超时丢弃当轮输出。外层仍读得到已经修改过的房间表。
    pub fn process(&mut self) -> Option<Vec<GraphwarEvent>> {
        self.process_with_clock(&Instant::now)
    }

    pub(super) fn process_with_clock(
        &mut self,
        now: &impl Fn() -> Instant,
    ) -> Option<Vec<GraphwarEvent>> {
        let mut events = Vec::new();
        let pending = loop {
            let event = match GraphwarStreamBuffer::read_event(&mut self.stream) {
                Ok(Some(event)) => event,
                Ok(None) => break None,
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => break Some(e),
                Err(_) => return None,
            };
            match event {
                GraphwarEvent::GameHeartbeat(_) => self.last_heartbeat = now(),
                GraphwarEvent::GameInfo(incoming) => {
                    // Preserve the wire event until the outgoing and stored copies are ready.
                    let mut info = incoming.clone();
                    let addr = &mut info.game_info.address;
                    if addr.ip() == self.local_ip {
                        addr.set_ip(self.peer_addr.ip());
                    }
                    let key = *addr;
                    let outgoing = GraphwarEvent::GameInfo(info);
                    self.rooms.insert(key, outgoing.clone());
                    events.push(outgoing);
                }
                GraphwarEvent::GameRemoved(mut removed) => {
                    let addr = &mut removed.game_address;
                    if addr.ip() == self.local_ip {
                        addr.set_ip(self.peer_addr.ip());
                    }
                    self.rooms.remove(addr);
                    events.push(GraphwarEvent::GameRemoved(removed));
                }
                _ => {}
            }
        };
        // The error stays live through the inclusive timeout check.
        let alive = now().duration_since(self.last_heartbeat) <= Duration::from_secs(60);
        drop(pending);
        alive.then_some(events)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::Arc;

    struct FailingRead(io::ErrorKind, Arc<io::Error>);

    impl PeekRead for FailingRead {
        fn peek(&mut self, _: &mut [u8]) -> io::Result<usize> {
            Err(io::Error::new(self.0, self.1.clone()))
        }

        fn read_exact(&mut self, _: &mut [u8]) -> io::Result<()> {
            unreachable!()
        }
    }

    #[test]
    fn provider_owns_would_block_through_timeout_check() {
        let limit = Duration::from_secs(60);
        for (kind, elapsed, expected) in [
            (io::ErrorKind::WouldBlock, limit, true),
            (
                io::ErrorKind::WouldBlock,
                limit + Duration::from_nanos(1),
                false,
            ),
            (io::ErrorKind::ConnectionReset, Duration::ZERO, false),
        ] {
            let start = Instant::now();
            let stream = FailingRead(kind, Arc::new(io::Error::other("probe")));
            let token = Arc::downgrade(&stream.1);
            let mut conn = ServerBrokerProviderConnectionServer {
                last_heartbeat: start,
                peer_addr: "192.0.2.1:1070".parse().unwrap(),
                stream,
                rooms: HashMap::new(),
                local_ip: "::1".parse().unwrap(),
            };
            let clocks = std::cell::Cell::new(0);
            let batch = conn.process_with_clock(&|| {
                clocks.set(clocks.get() + 1);
                assert_eq!(token.strong_count(), 2, "error dropped before elapsed");
                start + elapsed
            });
            assert_eq!(batch.is_some(), expected);
            assert_eq!(clocks.get(), usize::from(kind == io::ErrorKind::WouldBlock));
            assert_eq!(token.strong_count(), 1);
        }
    }
}
