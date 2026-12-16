//! Non-blocking TCP client and server connections for the global room broker directory.

use std::io::{self, Write};
use std::net::{SocketAddr, TcpStream};
use std::time::Instant;

use crate::graphwar_event::GraphwarEvent;
use crate::graphwar_server_connection_handler::ServerStream;
use crate::graphwar_stream_buffer::{GraphwarStreamBuffer, PeekRead};

/// TCP connection timeout in seconds when dialing the global room broker.
pub const CONNECT_TIMEOUT_SECS: u64 = 60;

/// Panic message used when `set_nonblocking(true)` fails on a broker socket.
pub const MSG_NONBLOCKING: &str = "Cannot set non-blocking";

/// Default protocol version reported during the broker handshake.
pub const VERSION: &str = "2.0.60";

/// Server-side broker request connection wrapping a non-blocking framed stream.
#[repr(C)]
#[derive(Debug)]
pub struct ServerBrokerRequestConnectionServer<S = TcpStream> {
    pub peer_addr: SocketAddr,
    pub buffer: GraphwarStreamBuffer<S>,
    pub connected_at: Instant,
}

impl<S: ServerStream> ServerBrokerRequestConnectionServer<S> {
    pub fn new(stream: S, peer_addr: SocketAddr) -> Self {
        stream.set_nonblocking(true).expect(MSG_NONBLOCKING);
        Self {
            peer_addr,
            buffer: GraphwarStreamBuffer::new(stream),
            connected_at: Instant::now(),
        }
    }
}

impl<S: Write> ServerBrokerRequestConnectionServer<S> {
    pub fn send_event(&mut self, event: &GraphwarEvent) -> io::Result<()> {
        self.buffer.write_event(event)
    }
}

impl<S: PeekRead> ServerBrokerRequestConnectionServer<S> {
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

/// Client-side broker directory connection wrapping a non-blocking framed stream.
#[repr(C)]
#[derive(Debug)]
pub struct ServerBrokerRequestConnectionClient<S = TcpStream> {
    #[cfg(not(windows))]
    pub connected_at: Instant,
    pub peer_addr: SocketAddr,
    pub buffer: GraphwarStreamBuffer<S>,
    #[cfg(windows)]
    pub connected_at: Instant,
}

impl<S: ServerStream> ServerBrokerRequestConnectionClient<S> {
    /// Wraps an established stream in non-blocking mode and records its peer address and timestamp.
    pub fn new(stream: S, peer_addr: SocketAddr) -> Self {
        stream.set_nonblocking(true).expect(MSG_NONBLOCKING);
        Self {
            connected_at: Instant::now(),
            peer_addr,
            buffer: GraphwarStreamBuffer::new(stream),
        }
    }
}

impl<S: Write> ServerBrokerRequestConnectionClient<S> {
    /// Writes a single framed event to the broker stream.
    pub fn send_event(&mut self, event: &GraphwarEvent) -> io::Result<()> {
        self.buffer.write_event(event)
    }
}

impl<S: PeekRead> ServerBrokerRequestConnectionClient<S> {
    /// Drains all complete events currently buffered on the socket.
    ///
    /// Partial frames, deserialization skips, or `WouldBlock` return the events collected so far.
    /// Hard read errors (including EOF) log to stdout and discard the entire batch by returning `None`.
    pub fn process(&mut self) -> Option<Vec<GraphwarEvent>> {
        let mut events = Vec::new();
        loop {
            match self.buffer.read_event() {
                Ok(Some(event)) => events.push(event),
                Ok(None) => return Some(events),
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => return Some(events),
                Err(e) => {
                    println!(
                        "[{}] src/server_broker_request_connection.rs:100 - Failed to read tcp_stream. {e}",
                        chrono::Utc::now()
                    );
                    return None;
                }
            }
        }
    }
}

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::server_broker_request_connection::*;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/server_broker_request_connection.rs"]
mod tests;
