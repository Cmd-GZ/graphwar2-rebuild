//! Not original game code: Godot bridge to scoped IPv6 TCP. This class moves
//! only socket I/O out of Godot; link.gd retains framing, retries and signals.

use godot::classes::RefCounted;
use godot::prelude::*;

use super::scoped_tcp::ScopedTcp;

#[derive(GodotClass)]
#[class(base = RefCounted)]
pub struct GwScopedTcp {
    base: Base<RefCounted>,
    transport: ScopedTcp,
}

#[godot_api]
impl IRefCounted for GwScopedTcp {
    fn init(base: Base<RefCounted>) -> Self {
        Self {
            base,
            transport: ScopedTcp::default(),
        }
    }
}

#[godot_api]
impl GwScopedTcp {
    /// False is an immediate input/socket error; true may still be Connecting.
    #[func]
    fn connect_to_host(&mut self, host: GString, port: i64, timeout_secs: f64) -> bool {
        self.transport
            .connect(&host.to_string(), port, timeout_secs)
            .is_ok()
    }

    #[func]
    fn poll(&mut self) {
        self.transport.poll();
    }

    /// NONE=0, CONNECTING=1, CONNECTED=2, ERROR=3 (StreamPeerTCP values).
    #[func]
    fn get_status(&self) -> i64 {
        self.transport.status as i64
    }

    #[func]
    fn queue_data(&mut self, bytes: PackedByteArray) -> bool {
        match self.transport.queue_data(bytes.as_slice()) {
            Ok(()) => true,
            Err(e) => {
                self.transport.last_error = e.to_string();
                false
            }
        }
    }

    /// Inspect get_status() after an empty read to distinguish WouldBlock/EOF/error.
    #[func]
    fn read_chunk(&mut self, max: i64) -> PackedByteArray {
        match self.transport.read_chunk(max.clamp(1, 65536) as usize) {
            Ok(bytes) => PackedByteArray::from(bytes.as_slice()),
            Err(_) => PackedByteArray::new(), // Core records the OS error and ERROR state.
        }
    }

    #[func]
    fn queued_bytes(&self) -> i64 {
        self.transport.queued_bytes() as i64
    }

    #[func]
    fn disconnect_from_host(&mut self) {
        self.transport.disconnect();
    }

    #[func]
    fn get_last_error(&self) -> GString {
        GString::from(self.transport.last_error.as_str())
    }

    /// Requested SocketAddr, retaining scope even on a failed connection.
    #[func]
    fn target_address(&self) -> GString {
        GString::from(
            self.transport
                .target
                .map(|a| a.to_string())
                .unwrap_or_default()
                .as_str(),
        )
    }

    /// Addresses actually returned by getpeername/getsockname after connect.
    #[func]
    fn peer_address(&self) -> GString {
        GString::from(
            self.transport
                .peer
                .map(|a| a.to_string())
                .unwrap_or_default()
                .as_str(),
        )
    }

    #[func]
    fn local_address(&self) -> GString {
        GString::from(
            self.transport
                .local
                .map(|a| a.to_string())
                .unwrap_or_default()
                .as_str(),
        )
    }
}
