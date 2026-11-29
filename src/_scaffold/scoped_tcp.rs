//! Not original game code: nonblocking TCP for scoped IPv6 addresses which
//! Godot's Windows IP_Address/StreamPeerTCP path cannot preserve.
//! Framing and connection/retry policy remain in the existing client link.

use socket2::{Domain, Protocol, Socket, Type};
use std::collections::VecDeque;
use std::io::{self, Read, Write};
use std::net::{Ipv6Addr, SocketAddr, SocketAddrV6};
use std::time::{Duration, Instant};

/// The same numeric values as StreamPeerTCP, for GwClientLink.step().
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
#[repr(i64)]
pub enum Status {
    None = 0,
    Connecting = 1,
    Connected = 2,
    Error = 3,
}

/// Validate at the GDScript/network boundary; never strip or resolve the zone.
/// Numeric Windows interface indices are the discovery transport's output.
pub fn parse_target(host: &str, port: i64) -> io::Result<SocketAddrV6> {
    let invalid = || {
        io::Error::new(
            io::ErrorKind::InvalidInput,
            "expected IPv6%numeric_scope and port 1..65535",
        )
    };
    let host = host.trim();
    let host = if host.starts_with('[') {
        host.strip_prefix('[')
            .and_then(|s| s.strip_suffix(']'))
            .ok_or_else(invalid)?
    } else {
        host
    };
    let (ip, scope) = host.split_once('%').ok_or_else(invalid)?;
    if scope.is_empty() || !scope.bytes().all(|b| b.is_ascii_digit()) {
        return Err(invalid());
    }
    let scope_id = scope.parse::<u32>().map_err(|_| invalid())?;
    let ip = ip.parse::<Ipv6Addr>().map_err(|_| invalid())?;
    // A link-local address without its interface is ambiguous. ::1%0 remains
    // useful for a real loopback smoke test, and is accepted by Windows.
    if ip.is_unicast_link_local() && scope_id == 0 {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "link-local IPv6 requires a nonzero interface scope",
        ));
    }
    let port = u16::try_from(port)
        .ok()
        .filter(|p| *p != 0)
        .ok_or_else(invalid)?;
    let target = SocketAddrV6::new(ip, port, 0, scope_id);
    // Keep the full SocketAddr, including sin6_scope_id, all the way into connect.
    Ok(target)
}

fn connect_pending(e: &io::Error) -> bool {
    e.kind() == io::ErrorKind::WouldBlock
        || matches!(e.raw_os_error(), Some(10036 | 10037)) // Winsock INPROGRESS/ALREADY
        || (cfg!(unix) && matches!(e.raw_os_error(), Some(115 | 36))) // Linux/macOS EINPROGRESS
}

// Winsock getpeername may return the target while a nonblocking connect is
// still pending. Only select's writable/exception sets establish completion.
#[cfg(windows)]
fn connect_ready(socket: &Socket) -> io::Result<bool> {
    use std::os::windows::io::AsRawSocket;
    #[repr(C)]
    struct FdSet {
        count: u32,
        sockets: [usize; 64],
    }
    #[repr(C)]
    struct TimeVal {
        secs: i32,
        micros: i32,
    }
    #[link(name = "Ws2_32")]
    extern "system" {
        fn select(
            nfds: i32,
            read: *mut FdSet,
            write: *mut FdSet,
            except: *mut FdSet,
            timeout: *const TimeVal,
        ) -> i32;
        fn WSAGetLastError() -> i32;
    }
    let mut write = FdSet {
        count: 1,
        sockets: [0; 64],
    };
    write.sockets[0] = socket.as_raw_socket() as usize;
    let mut except = FdSet {
        count: 1,
        sockets: write.sockets,
    };
    let timeout = TimeVal { secs: 0, micros: 0 };
    // All FFI pointers refer to live C-layout values, and fd_count is one.
    let ready = unsafe { select(0, std::ptr::null_mut(), &mut write, &mut except, &timeout) };
    if ready < 0 {
        return Err(io::Error::from_raw_os_error(unsafe { WSAGetLastError() }));
    }
    if except.count != 0 {
        return Err(socket.take_error()?.unwrap_or_else(|| {
            io::Error::new(
                io::ErrorKind::ConnectionRefused,
                "Winsock reported connection failure",
            )
        }));
    }
    Ok(write.count != 0)
}

pub struct ScopedTcp {
    socket: Option<Socket>,
    pub status: Status,
    pub last_error: String,
    pub target: Option<SocketAddrV6>,
    pub peer: Option<SocketAddr>,
    pub local: Option<SocketAddr>,
    started: Instant,
    timeout: Duration,
    pending: VecDeque<Vec<u8>>,
    offset: usize,
    queued: usize,
}

impl Default for ScopedTcp {
    fn default() -> Self {
        Self {
            socket: None,
            status: Status::None,
            last_error: String::new(),
            target: None,
            peer: None,
            local: None,
            started: Instant::now(),
            timeout: Duration::ZERO,
            pending: VecDeque::new(),
            offset: 0,
            queued: 0,
        }
    }
}

impl ScopedTcp {
    pub fn connect(&mut self, host: &str, port: i64, timeout_secs: f64) -> io::Result<()> {
        self.disconnect();
        self.last_error.clear();
        self.target = None;
        self.peer = None;
        self.local = None;
        let result = (|| {
            let target = parse_target(host, port)?;
            self.target = Some(target);
            self.timeout = Duration::try_from_secs_f64(timeout_secs)
                .ok()
                .filter(|t| !t.is_zero())
                .ok_or_else(|| {
                    io::Error::new(
                        io::ErrorKind::InvalidInput,
                        "connection timeout must be finite and positive",
                    )
                })?;
            let socket = Socket::new(Domain::IPV6, Type::STREAM, Some(Protocol::TCP))?;
            socket.set_nonblocking(true)?;
            // Windows disallows socket option changes while connect is pending.
            socket.set_tcp_nodelay(true)?;
            self.started = Instant::now();
            match socket.connect(&SocketAddr::V6(target).into()) {
                Ok(()) => self.status = Status::Connected,
                Err(e) if connect_pending(&e) => self.status = Status::Connecting,
                Err(e) => return Err(e),
            }
            self.socket = Some(socket);
            if self.status == Status::Connected {
                self.record_addresses()?;
            }
            Ok(())
        })();
        if let Err(ref e) = result {
            self.fail(e);
        }
        result
    }

    pub fn poll(&mut self) {
        if self.status == Status::Connecting {
            let result = self.complete_connect(Instant::now());
            if let Err(e) = result {
                self.fail(&e);
            }
        }
        if self.status == Status::Connected {
            if let Err(e) = self.flush() {
                self.fail(&e);
            }
        }
    }

    fn complete_connect(&mut self, now: Instant) -> io::Result<()> {
        let socket = self.socket.as_ref().unwrap();
        #[cfg(windows)]
        if !connect_ready(socket)? {
            return if now.duration_since(self.started) >= self.timeout {
                Err(io::Error::new(
                    io::ErrorKind::TimedOut,
                    "scoped TCP connection timed out",
                ))
            } else {
                Ok(())
            };
        }
        if let Some(e) = socket.take_error()? {
            return Err(e);
        }
        // SO_ERROR == 0 alone does NOT mean an asynchronous connect completed.
        // Windows also requires readiness above before getpeername is meaningful.
        match socket.peer_addr() {
            Ok(_) => {
                self.record_addresses()?;
                self.status = Status::Connected;
            }
            Err(e) if e.kind() == io::ErrorKind::NotConnected || connect_pending(&e) => {
                if now.duration_since(self.started) >= self.timeout {
                    return Err(io::Error::new(
                        io::ErrorKind::TimedOut,
                        "scoped TCP connection timed out",
                    ));
                }
            }
            Err(e) => return Err(e),
        }
        Ok(())
    }

    fn record_addresses(&mut self) -> io::Result<()> {
        let socket = self.socket.as_ref().unwrap();
        self.peer = socket.peer_addr()?.as_socket();
        self.local = socket.local_addr()?.as_socket();
        Ok(())
    }

    /// Accepted data is retained until written, including across WouldBlock and
    /// short writes. Each poll has a byte budget so a busy socket cannot monopolize
    /// the Godot frame. Success means accepted into this connection's write queue.
    pub fn queue_data(&mut self, bytes: &[u8]) -> io::Result<()> {
        if self.status != Status::Connected {
            return Err(io::Error::new(
                io::ErrorKind::NotConnected,
                "scoped TCP is not connected",
            ));
        }
        if !bytes.is_empty() {
            self.pending.push_back(bytes.to_vec());
            self.queued += bytes.len();
        }
        let result = self.flush();
        if let Err(ref e) = result {
            self.fail(e);
        }
        result
    }

    fn flush(&mut self) -> io::Result<()> {
        let socket = self.socket.as_ref().unwrap();
        let mut budget = 64 * 1024;
        while budget > 0 {
            let Some(front) = self.pending.front() else {
                break;
            };
            let end = front.len().min(self.offset + budget);
            match (&*socket).write(&front[self.offset..end]) {
                Ok(0) => {
                    return Err(io::Error::new(
                        io::ErrorKind::WriteZero,
                        "scoped TCP write returned zero",
                    ))
                }
                Ok(n) => {
                    self.offset += n;
                    self.queued -= n;
                    budget -= n;
                    if self.offset == front.len() {
                        self.pending.pop_front();
                        self.offset = 0;
                    }
                }
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => break,
                Err(e) if e.kind() == io::ErrorKind::Interrupted => continue,
                Err(e) => return Err(e),
            }
        }
        Ok(())
    }

    /// One real nonblocking read. Empty + Connected means WouldBlock; empty +
    /// None means EOF. Bytes preceding EOF are returned before the close state,
    /// allowing link.gd to deliver the final complete frames before link_closed.
    pub fn read_chunk(&mut self, max: usize) -> io::Result<Vec<u8>> {
        if self.status != Status::Connected {
            return Ok(Vec::new());
        }
        let mut bytes = vec![0; max.clamp(1, 64 * 1024)];
        loop {
            match self.socket.as_ref().unwrap().read(&mut bytes) {
                Ok(0) => {
                    self.disconnect();
                    return Ok(Vec::new());
                }
                Ok(n) => {
                    bytes.truncate(n);
                    return Ok(bytes);
                }
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => return Ok(Vec::new()),
                Err(e) if e.kind() == io::ErrorKind::Interrupted => continue,
                Err(e) => {
                    self.fail(&e);
                    return Err(e);
                }
            }
        }
    }

    pub fn queued_bytes(&self) -> usize {
        self.queued
    }

    pub fn disconnect(&mut self) {
        self.socket = None;
        self.pending.clear();
        self.offset = 0;
        self.queued = 0;
        self.status = Status::None;
    }

    fn fail(&mut self, error: &io::Error) {
        self.disconnect();
        self.last_error = error.to_string();
        self.status = Status::Error;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::{Shutdown, TcpListener, TcpStream};
    use std::thread;

    fn wait_for(mut condition: impl FnMut() -> bool) {
        let deadline = Instant::now() + Duration::from_secs(5);
        while !condition() {
            assert!(Instant::now() < deadline, "socket test timed out");
            thread::sleep(Duration::from_millis(1));
        }
    }

    fn connected_pair(host: &str) -> (ScopedTcp, TcpStream) {
        let target = parse_target(host, 1).unwrap();
        let listener =
            TcpListener::bind(SocketAddrV6::new(*target.ip(), 0, 0, target.scope_id())).unwrap();
        listener.set_nonblocking(true).unwrap();
        let mut client = ScopedTcp::default();
        client
            .connect(host, listener.local_addr().unwrap().port() as i64, 2.0)
            .unwrap();
        wait_for(|| {
            client.poll();
            assert_ne!(client.status, Status::Error, "{}", client.last_error);
            client.status == Status::Connected
        });
        let mut accepted = None;
        wait_for(|| match listener.accept() {
            Ok((s, _)) => {
                accepted = Some(s);
                true
            }
            Err(e) if e.kind() == io::ErrorKind::WouldBlock => false,
            Err(e) => panic!("accept: {e}"),
        });
        let server = accepted.unwrap();
        server.set_nonblocking(true).unwrap();
        (client, server)
    }

    #[test]
    fn validates_numeric_scope_and_port_without_discarding_it() {
        let a = parse_target("[fe80::1234%15]", 42968).unwrap();
        assert_eq!(a.scope_id(), 15);
        assert_eq!(a.to_string(), "[fe80::1234%15]:42968");
        assert!(parse_target("::1%0", 1).is_ok());
        for host in [
            "fe80::1",
            "fe80::1%0",
            "fe80::1%WLAN",
            "fe80::1%-1",
            "fe80::1%4294967296",
            "::1%",
            "::1%1%2",
            "127.0.0.1%1",
            "[::1%0",
            "::1%0]",
        ] {
            assert!(parse_target(host, 1).is_err(), "{host}");
        }
        for port in [-1, 0, 65536, i64::MAX] {
            assert!(parse_target("::1%0", port).is_err());
        }
        let mut client = ScopedTcp::default();
        for timeout in [0.0, -1.0, f64::NAN, f64::INFINITY] {
            assert!(client.connect("::1%0", 1, timeout).is_err());
            assert_eq!(client.status, Status::Error);
            assert!(client.socket.is_none());
        }
    }

    #[test]
    fn real_scoped_round_trip_partial_reads_and_eof() {
        let host = std::env::var("GW_SCOPED_TCP_TEST_HOST").unwrap_or_else(|_| "::1%0".into());
        let (mut client, mut server) = connected_pair(&host);
        let target = client.target.unwrap();
        let peer = client.peer.unwrap();
        let local = client.local.unwrap();
        assert_eq!(peer.ip(), *target.ip());
        assert_eq!(peer.port(), target.port());
        if target.ip().is_unicast_link_local() {
            assert_eq!(
                match peer {
                    SocketAddr::V6(a) => a.scope_id(),
                    _ => 0,
                },
                target.scope_id()
            );
        }
        println!("real TCP target={target}, peer={peer}, local={local}");
        client.queue_data(b"\0\x05hello").unwrap();
        let mut received = Vec::new();
        let mut chunk = [0; 2];
        wait_for(|| {
            client.poll();
            match server.read(&mut chunk) {
                Ok(n) => received.extend_from_slice(&chunk[..n]),
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => {}
                Err(e) => panic!("server read: {e}"),
            }
            received.len() == 7
        });
        assert_eq!(received, b"\0\x05hello");
        server.set_nonblocking(false).unwrap();
        server.write_all(b"\0\x05world").unwrap();
        server.shutdown(Shutdown::Write).unwrap();
        let mut reply = Vec::new();
        wait_for(|| {
            reply.extend(client.read_chunk(2).unwrap());
            client.status == Status::None
        });
        assert_eq!(reply, b"\0\x05world");
        assert!(client.socket.is_none());
        assert_eq!(client.queued_bytes(), 0);
    }

    #[test]
    fn real_backpressure_keeps_partial_writes_in_order_and_clears_on_reconnect() {
        let (mut client, mut server) = connected_pair("::1%0");
        client
            .socket
            .as_ref()
            .unwrap()
            .set_send_buffer_size(1024)
            .unwrap();
        let data: Vec<u8> = (0..2 * 1024 * 1024).map(|i| (i % 251) as u8).collect();
        client.queue_data(&data).unwrap();
        client.queue_data(b"next frame").unwrap();
        assert!(
            client.queued_bytes() > 0,
            "test must exercise a partial queued write"
        );
        // Let the small OS send buffer fill while the peer deliberately does not read.
        for _ in 0..100 {
            client.poll();
        }
        assert!(
            client.queued_bytes() > 0,
            "test must exercise TCP backpressure"
        );
        let mut received = Vec::new();
        let mut chunk = [0; 64 * 1024];
        wait_for(|| {
            client.poll();
            loop {
                match server.read(&mut chunk) {
                    Ok(0) => panic!("unexpected server EOF"),
                    Ok(n) => received.extend_from_slice(&chunk[..n]),
                    Err(e) if e.kind() == io::ErrorKind::WouldBlock => break,
                    Err(e) => panic!("server read: {e}"),
                }
            }
            received.len() == data.len() + 10
        });
        assert_eq!(&received[..data.len()], data);
        assert_eq!(&received[data.len()..], b"next frame");
        assert_eq!(client.queued_bytes(), 0);
        client.queue_data(&data).unwrap();
        assert!(client.queued_bytes() > 0);
        let listener = TcpListener::bind("[::1]:0").unwrap();
        client
            .connect("::1%0", listener.local_addr().unwrap().port() as i64, 2.0)
            .unwrap();
        assert_eq!(client.queued_bytes(), 0);
        wait_for(|| {
            client.poll();
            client.status == Status::Connected
        });
        let (mut replacement, _) = listener.accept().unwrap();
        replacement.set_nonblocking(true).unwrap();
        client.queue_data(b"fresh").unwrap();
        let mut fresh = Vec::new();
        wait_for(|| match replacement.read(&mut chunk) {
            Ok(n) => {
                fresh.extend_from_slice(&chunk[..n]);
                fresh.len() >= 5
            }
            Err(e) if e.kind() == io::ErrorKind::WouldBlock => false,
            Err(e) => panic!("replacement read: {e}"),
        });
        assert_eq!(
            fresh, b"fresh",
            "old queued bytes must not enter a replacement connection"
        );
        client.disconnect();
        assert_eq!(client.queued_bytes(), 0);
        assert!(client.socket.is_none());
        assert!(client.queue_data(b"closed").is_err());
        assert!(client.connect("fe80::1%WLAN", 1, 1.0).is_err());
        assert_eq!(client.status, Status::Error);
        assert!(client.socket.is_none());
    }

    #[test]
    fn real_refused_connection_is_an_error_and_cleanup_releases_socket() {
        let listener = TcpListener::bind("[::1]:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        drop(listener);
        let mut client = ScopedTcp::default();
        let _ = client.connect("::1%0", port as i64, 4.0);
        wait_for(|| {
            client.poll();
            client.status == Status::Error
        });
        println!("real closed-port error: {}", client.last_error);
        assert!(!client.last_error.is_empty());
        #[cfg(windows)]
        assert!(
            client.last_error.contains("10061"),
            "expected WSAECONNREFUSED, got {}",
            client.last_error
        );
        assert!(client.socket.is_none());
        client.disconnect();
        assert_eq!(client.status, Status::None);
    }

    #[test]
    fn expired_pending_connect_releases_actual_socket() {
        // A nonblocking socket with no connect initiated has no peer, exactly the
        // OS state complete_connect handles while a SYN is pending. Advance only
        // the clock, retaining real getpeername/SO_ERROR calls and real cleanup.
        let mut client = ScopedTcp::default();
        let socket = Socket::new(Domain::IPV6, Type::STREAM, Some(Protocol::TCP)).unwrap();
        socket.set_nonblocking(true).unwrap();
        client.socket = Some(socket);
        client.status = Status::Connecting;
        client.timeout = Duration::from_millis(10);
        client.started = Instant::now() - Duration::from_millis(20);
        client.poll();
        assert_eq!(client.status, Status::Error);
        assert!(
            client.last_error.contains("timed out"),
            "{}",
            client.last_error
        );
        assert!(client.socket.is_none());
    }
}
