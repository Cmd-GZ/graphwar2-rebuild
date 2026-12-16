//! Scripted byte streams for the server. Match the oracle's 9/17 byte OS limits.

use gw2_rebuild::graphwar_server_connection_handler::{ServerListener, ServerStream};
use gw2_rebuild::graphwar_stream_buffer::PeekRead;
use std::cell::RefCell;
use std::collections::{BTreeMap, VecDeque};
use std::io::{self, Read, Write};
use std::net::{IpAddr, Shutdown, SocketAddr};
use std::rc::Rc;

#[derive(Default)]
pub struct IoState {
    pub accept: VecDeque<(u32, IpAddr)>,
    pub input: BTreeMap<u32, Option<VecDeque<u8>>>,
    pub output: BTreeMap<u32, Vec<u8>>,
    pub fail: Vec<u32>,
    pub on_empty: BTreeMap<u32, io::ErrorKind>,
    pub writes: BTreeMap<u32, VecDeque<Result<usize, io::ErrorKind>>>,
    pub errors: Vec<u32>,
    pub closed: Vec<u32>,
    pub before_header: Option<Box<dyn FnMut(u32)>>,
}

#[derive(Clone, Default)]
pub struct Listener(pub Rc<RefCell<IoState>>);

pub struct Stream {
    pub fd: u32,
    io: Rc<RefCell<IoState>>,
}

impl Listener {
    pub fn stream(&self, fd: u32) -> Stream {
        self.0
            .borrow_mut()
            .input
            .entry(fd)
            .or_insert_with(|| Some(VecDeque::new()));
        Stream {
            fd,
            io: self.0.clone(),
        }
    }
}

impl ServerListener for Listener {
    type Stream = Stream;

    fn local_addr(&self) -> io::Result<SocketAddr> {
        Ok("[::]:9876".parse().unwrap())
    }

    fn set_nonblocking(&self, flag: bool) -> io::Result<()> {
        assert!(flag);
        Ok(())
    }

    fn accept(&self) -> io::Result<(Stream, SocketAddr)> {
        let (fd, ip) = self
            .0
            .borrow_mut()
            .accept
            .pop_front()
            .ok_or(io::ErrorKind::WouldBlock)?;
        Ok((self.stream(fd), SocketAddr::new(ip, 1000 + fd as u16)))
    }
}

impl ServerStream for Stream {
    fn set_nonblocking(&self, flag: bool) -> io::Result<()> {
        assert!(flag);
        Ok(())
    }

    fn shutdown(&self, how: Shutdown) -> io::Result<()> {
        assert_eq!(how, Shutdown::Both);
        self.io.borrow_mut().closed.push(self.fd);
        Ok(())
    }
}

impl PeekRead for Stream {
    fn peek(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        if buf.len() == 2 {
            if let Some(callback) = &mut self.io.borrow_mut().before_header {
                callback(self.fd);
            }
        }
        let io = self.io.borrow();
        let Some(input) = &io.input[&self.fd] else {
            return Ok(0);
        };
        if input.is_empty() {
            return match io.on_empty.get(&self.fd) {
                Some(io::ErrorKind::UnexpectedEof) => Ok(0),
                Some(&kind) => Err(kind.into()),
                None => Err(io::ErrorKind::WouldBlock.into()),
            };
        }
        for (to, from) in buf.iter_mut().zip(input) {
            *to = *from;
        }
        Ok(buf.len().min(input.len()))
    }

    fn read_exact(&mut self, buf: &mut [u8]) -> io::Result<()> {
        let mut io = self.io.borrow_mut();
        let input = io.input.get_mut(&self.fd).unwrap().as_mut().unwrap();
        for part in buf.chunks_mut(9) {
            input.read_exact(part)?;
        }
        Ok(())
    }
}

impl Write for Stream {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        let mut io = self.io.borrow_mut();
        if io.fail.contains(&self.fd) {
            io.errors.push(self.fd);
            return Err(io::ErrorKind::WouldBlock.into());
        }
        let limit = io.writes.get_mut(&self.fd).and_then(VecDeque::pop_front).unwrap_or(Ok(17))?;
        let n = buf.len().min(limit);
        io.output
            .entry(self.fd)
            .or_default()
            .extend_from_slice(&buf[..n]);
        Ok(n)
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}
