//! Read one full tiny_http reply, servicing requests on the calling thread.
use serde_json::{json, Value};
use std::io::{Read, Write};
use std::net::{Ipv4Addr, TcpStream};
use std::time::{Duration, Instant};

pub fn exchange(port: u16, url: &str, mut process: impl FnMut()) -> Value {
    let mut peer = TcpStream::connect((Ipv4Addr::LOCALHOST, port)).unwrap();
    write!(
        peer,
        "GET {url} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"
    )
    .unwrap();
    peer.set_nonblocking(true).unwrap();
    let deadline = Instant::now() + Duration::from_secs(5);
    let mut data = Vec::new();
    loop {
        assert!(Instant::now() < deadline, "no response for {url}");
        process();
        let mut buf = [0u8; 1024];
        match peer.read(&mut buf) {
            Ok(0) => break,
            Ok(n) => data.extend_from_slice(&buf[..n]),
            Err(err) if err.kind() == std::io::ErrorKind::WouldBlock => {
                std::thread::sleep(Duration::from_millis(1));
            }
            Err(err) => panic!("{err}"),
        }
    }
    let text = std::str::from_utf8(&data).unwrap();
    let (head, body) = text.split_once("\r\n\r\n").unwrap();
    let status: u16 = head.split_whitespace().nth(1).unwrap().parse().unwrap();
    let mime = head
        .lines()
        .find_map(|line| line.strip_prefix("Content-Type: "));
    json!([status, mime, body])
}
