//! 〔观测〕Windows 2.0.60 目录与房间提供端之间的连接。RVA 见各入口。
//! 浏览侧连接另见 `server_broker_request_connection`。

use crate::graphwar_event::GraphwarEvent;
use crate::graphwar_server_connection_handler::ServerStream;
use crate::graphwar_stream_buffer::{GraphwarStreamBuffer, PeekRead};
use crate::server_broker_request_connection::MSG_NONBLOCKING;
use std::collections::HashMap;
use std::io::{self, Write};
use std::net::{IpAddr, Ipv6Addr, SocketAddr, TcpStream};
use std::time::{Duration, Instant};

#[repr(C)]
pub struct ServerBrokerProviderConnectionClient<S = TcpStream> {
    pub peer_addr: SocketAddr,
    pub buffer: GraphwarStreamBuffer<S>,
}

impl<S: ServerStream> ServerBrokerProviderConnectionClient<S> {
    /// 0x19e850..0x19e890。房间提供端的发送对象只包含地址和流。
    pub fn new(stream: S, peer_addr: SocketAddr) -> Self {
        stream.set_nonblocking(true).expect(MSG_NONBLOCKING);
        Self {
            peer_addr,
            buffer: GraphwarStreamBuffer::new(stream),
        }
    }
}

impl<S: Write> ServerBrokerProviderConnectionClient<S> {
    /// 0x19e840 → 0xe7c40。
    pub fn send_event(&mut self, event: &GraphwarEvent) -> io::Result<()> {
        self.buffer.write_event(event)
    }
}

/// 0x19ea14..0x19ea51。每条提供端连接各有一张表，完整列表直接借用其中的事件。
#[repr(C)]
pub struct ServerBrokerProviderConnectionServer<S = TcpStream> {
    pub last_heartbeat: Instant,
    pub peer_addr: SocketAddr,
    pub buffer: GraphwarStreamBuffer<S>,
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
            buffer: GraphwarStreamBuffer::new(stream),
            rooms: HashMap::new(),
            last_heartbeat: Instant::now(),
            local_ip: IpAddr::V6(Ipv6Addr::LOCALHOST),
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
        loop {
            let mut event = match self.buffer.read_event() {
                Ok(Some(event)) => event,
                Ok(None) => break,
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => break,
                Err(_) => return None,
            };
            match &mut event {
                GraphwarEvent::GameHeartbeat(_) => {
                    // 0x19ed60 是读取循环内唯一更新计时的位置。
                    self.last_heartbeat = now();
                    continue;
                }
                GraphwarEvent::GameInfo(info) => {
                    let addr = &mut info.game_info.address;
                    if addr.ip() == self.local_ip {
                        addr.set_ip(self.peer_addr.ip());
                    }
                    // 0x19f170..0x19f18f。是否处于 Setup 由浏览客户端判断。
                    self.rooms.insert(*addr, event.clone());
                }
                GraphwarEvent::GameRemoved(removed) => {
                    let addr = &mut removed.game_address;
                    if addr.ip() == self.local_ip {
                        addr.set_ip(self.peer_addr.ip());
                    }
                    self.rooms.remove(addr);
                }
                _ => continue,
            }
            events.push(event);
        }
        // 0x19f299 / 0x19f2cf。恰好 60 s 仍有效，含纳秒参与比较。
        (now().duration_since(self.last_heartbeat) <= Duration::from_secs(60)).then_some(events)
    }
}
