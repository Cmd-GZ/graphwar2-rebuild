//! Connection IP ban tracking for hosted multiplayer rooms.
//! Maps active connection IDs to peer IP addresses and checks membership in the banned IP set.

use std::cell::RefCell;
use std::collections::{HashMap, HashSet};
use std::net::IpAddr;
use std::rc::Rc;

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::graphwar_ban_list::*;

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
        if self.by_connection.is_empty() {
            return false;
        }
        let Some(target) = self.by_connection.get(&connection) else {
            return false;
        };
        if self.banned.is_empty() {
            return false;
        }
        self.banned.contains(target)
    }
}
