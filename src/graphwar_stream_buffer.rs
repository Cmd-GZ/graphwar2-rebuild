//! Length-prefixed TCP framing for `GraphwarEvent` messages.
//!
//! Encodes events as a 2-byte big-endian payload length followed by UTF-8 JSON,
//! and peeks full frames before consuming bytes from the underlying stream.

use crate::graphwar_event::GraphwarEvent;
use std::io::{self, Write};

/// Length prefix size in bytes (big-endian `u16`).
pub const LEN_PREFIX_LEN: usize = 2;

/// Maximum accepted incoming payload length in bytes; larger frames are rejected.
pub const MAX_MESSAGE_LEN: usize = 0x1000;

/// Maximum outgoing payload length in bytes (`u16::MAX`).
pub const MAX_FRAME_PAYLOAD: usize = 0xffff;

/// Error message returned when the initial header peek observes EOF (0 bytes).
pub const MSG_CONNECTION_LOST: &str = "Connection Lost";

/// Error message returned when an incoming frame exceeds [`MAX_MESSAGE_LEN`].
pub const MSG_TOO_LARGE: &str = "Message too large";

/// Error message returned when JSON serialization of an event fails.
pub const MSG_SERIALIZE_FAILED: &str = "Failed to serialize event.";

/// Error message returned when writing the length prefix or payload to the stream fails.
pub const MSG_WRITE_FAILED: &str = "Failed to write to tcp_stream.";

/// Error message returned when a serialized payload exceeds [`MAX_FRAME_PAYLOAD`].
pub const MSG_WRITE_TOO_LONG: &str = "Failed to write to tcp_stream. Message too long.";

/// Transport abstraction supporting non-consuming peeks alongside exact reads.
pub trait PeekRead {
    /// Copies available bytes into `buf` without consuming them from the stream.
    fn peek(&mut self, buf: &mut [u8]) -> io::Result<usize>;
    /// Reads the exact number of bytes required to fill `buf`.
    fn read_exact(&mut self, buf: &mut [u8]) -> io::Result<()>;
}

impl PeekRead for std::net::TcpStream {
    fn peek(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        std::net::TcpStream::peek(self, buf)
    }

    fn read_exact(&mut self, buf: &mut [u8]) -> io::Result<()> {
        io::Read::read_exact(self, buf)
    }
}

impl<T: PeekRead + ?Sized> PeekRead for &mut T {
    fn peek(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        (**self).peek(buf)
    }

    fn read_exact(&mut self, buf: &mut [u8]) -> io::Result<()> {
        (**self).read_exact(buf)
    }
}

impl PeekRead for &[u8] {
    fn peek(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        let n = buf.len().min(self.len());
        buf[..n].copy_from_slice(&self[..n]);
        Ok(n)
    }

    fn read_exact(&mut self, buf: &mut [u8]) -> io::Result<()> {
        io::Read::read_exact(self, buf)
    }
}

/// Framed event reader and writer wrapping an underlying byte stream.
#[derive(Debug)]
pub struct GraphwarStreamBuffer<S> {
    /// Underlying transport stream (typically `TcpStream`).
    pub stream: S,
}

impl<S> GraphwarStreamBuffer<S> {
    /// Wraps `stream` in a framed event buffer.
    pub fn new(stream: S) -> Self {
        GraphwarStreamBuffer { stream }
    }
}

impl<S: PeekRead> GraphwarStreamBuffer<S> {
    /// Attempts to read one complete event frame without consuming partial frames.
    ///
    /// Returns `Ok(None)` when fewer bytes than a full frame are currently buffered,
    /// or when a complete frame's JSON payload fails to deserialize after consumption.
    /// Returns an `Err` on EOF (`0` bytes on initial peek), oversized frames, or I/O errors.
    pub fn read_event(&mut self) -> io::Result<Option<GraphwarEvent>> {
        let mut head = vec![0u8; LEN_PREFIX_LEN];
        match self.stream.peek(&mut head)? {
            0 => return Err(io::Error::other(MSG_CONNECTION_LOST)),
            LEN_PREFIX_LEN => {}
            _ => return Ok(None),
        }

        let len = decode_len([head[0], head[1]]) as usize;
        if len > MAX_MESSAGE_LEN {
            return Err(io::Error::other(MSG_TOO_LARGE));
        }
        let mut frame = vec![0u8; LEN_PREFIX_LEN + len];
        if self.stream.peek(&mut frame)? != frame.len() {
            return Ok(None);
        }
        self.stream.read_exact(&mut frame)?;
        Ok(GraphwarEvent::deserialize(&frame[LEN_PREFIX_LEN..]))
    }
}

impl<S: Write> GraphwarStreamBuffer<S> {
    /// Serializes `event` and writes its 2-byte big-endian length prefix followed by the payload.
    pub fn write_event(&mut self, event: &GraphwarEvent) -> io::Result<()> {
        let payload = event
            .serialize()
            .ok_or_else(|| io::Error::other(MSG_SERIALIZE_FAILED))?;
        let prefix = Vec::from(
            encode_len(payload.len()).ok_or_else(|| io::Error::other(MSG_WRITE_TOO_LONG))?,
        );
        self.stream
            .write_all(&prefix)
            .and_then(|()| self.stream.write_all(&payload))
            .map_err(|_| io::Error::other(MSG_WRITE_FAILED))
    }
}

/// Encodes `len` as a 2-byte big-endian prefix if it fits in `u16`.
pub fn encode_len(len: usize) -> Option<[u8; LEN_PREFIX_LEN]> {
    if len > MAX_FRAME_PAYLOAD {
        return None;
    }
    Some((len as u16).to_be_bytes())
}

/// Decodes a 2-byte big-endian length prefix.
pub fn decode_len(prefix: [u8; LEN_PREFIX_LEN]) -> u16 {
    u16::from_be_bytes(prefix)
}

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_stream_buffer::*;
