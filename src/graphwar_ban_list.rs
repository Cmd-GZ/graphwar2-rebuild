//! Connection IP ban tracking for hosted multiplayer rooms.
//! Maps active connection IDs to peer IP addresses and checks membership in the banned IP set.

use std::cell::RefCell;
use std::collections::{HashMap, HashSet};
use std::net::IpAddr;
use std::rc::Rc;

/// Peer IP address tracked for connection-level bans.
pub type BanTarget = IpAddr;

#[derive(Debug, Default)]
#[repr(C)]
pub struct GraphwarBanList {
    /// Set of banned peer IP addresses.
    pub banned: HashSet<BanTarget>,
    /// Mapping from active connection ID to its peer IP address.
    pub by_connection: HashMap<u32, BanTarget>,
}

#[cfg(target_pointer_width = "64")]
const _: () = assert!(std::mem::size_of::<GraphwarBanList>() == 96);

impl GraphwarBanList {
    /// Creates an empty shared ban list.
    pub fn new() -> Rc<RefCell<Self>> {
        Rc::new(RefCell::new(Self::default()))
    }

    /// Returns `true` if `connection` is mapped to an IP address currently present in `banned`.
    pub fn is_connection_banned(&self, connection: u32) -> bool {
        match self.by_connection.get(&connection) {
            Some(target) => self.banned.contains(target),
            None => false,
        }
    }

    #[inline]
    pub(crate) fn register_connection(&mut self, connection_id: u32, ip: BanTarget) {
        self.by_connection.insert(connection_id, ip);
    }

    #[inline]
    pub(crate) fn deregister_connection(&mut self, connection_id: u32) {
        self.by_connection.remove(&connection_id);
    }

    #[inline]
    pub(crate) fn get_connection_ip(&self, connection_id: u32) -> Option<BanTarget> {
        self.by_connection.get(&connection_id).copied()
    }

    #[inline]
    pub(crate) fn ban_ip(&mut self, ip: BanTarget) {
        self.banned.insert(ip);
    }

    #[inline]
    pub(crate) fn clear_bans(&mut self) {
        self.banned.clear();
    }
}
