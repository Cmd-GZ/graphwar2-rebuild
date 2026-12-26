//! Reverse-engineering audit metadata and basic-block probes for `graphwar_shot_calculator`.

use crate::graphwar_obstacle_manager::GraphwarObstacleData;
use crate::graphwar_shot_calculator::GraphwarShotCalculator;
use std::sync::{Arc, Mutex};

/// Compatibility name for callers constructing a diagnostic configuration.
pub type ShotConfig = GraphwarShotCalculator;

impl Default for GraphwarShotCalculator {
    fn default() -> Self {
        Self {
            step: 0.0,
            mask: Arc::new(Mutex::new(GraphwarObstacleData { cells: Vec::new() })),
            positions: Default::default(),
            life: Default::default(),
            turn: Default::default(),
            functions: Default::default(),
            teams: Default::default(),
            rasterize_obstacles: false,
            function_mode: Default::default(),
            enabled: false,
            count_obstacles: false,
        }
    }
}

/// Probe outcome for a `u32` hashbrown `RawTable::find` lookup.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Probe {
    /// Key matched at the returned bucket index.
    Hit(usize),
    /// Lookup terminated at a group containing an `EMPTY` (`0xFF`) control byte.
    Miss,
    /// Probe exceeded `max_groups` because no `EMPTY` control byte existed in the table.
    NoEmptySlot,
}

impl Probe {
    /// Returns whether the lookup matched a bucket.
    pub fn is_hit(self) -> bool {
        matches!(self, Probe::Hit(_))
    }
}

/// Simulates hashbrown `RawTable::find` triangular group probing for 4-byte `u32` keys.
#[must_use]
pub fn hashbrown_find_u32(
    hash: u64,
    mask: usize,
    ctrl: &[u8],
    buckets: &[u32],
    key: u32,
    max_groups: usize,
) -> Probe {
    let h2 = ((hash >> 57) as u8) & 0x7f;
    let mut pos = (hash as usize) & mask;
    let mut stride = 0usize;
    let mut groups = 0usize;
    loop {
        groups += 1;
        if groups > max_groups {
            return Probe::NoEmptySlot;
        }
        for bit in 0..16usize {
            if ctrl[pos + bit] == h2 {
                let idx = (pos + bit) & mask;
                if buckets[idx] == key {
                    return Probe::Hit(idx);
                }
            }
        }
        if ctrl[pos..pos + 16].iter().any(|&c| c == 0xff) {
            return Probe::Miss;
        }
        pos = pos.wrapping_add(stride).wrapping_add(16) & mask;
        stride += 16;
    }
}

/// Computes SipHash-1-3 over a 4-byte little-endian `u32` key.
#[must_use]
pub fn sip13_hash_u32(k0: u64, k1: u64, v: u32) -> u64 {
    #[inline(always)]
    fn sipround(st: &mut [u64; 4]) {
        let [ref mut v0, ref mut v1, ref mut v2, ref mut v3] = *st;
        *v0 = v0.wrapping_add(*v1);
        *v1 = v1.rotate_left(13);
        *v1 ^= *v0;
        *v0 = v0.rotate_left(32);
        *v2 = v2.wrapping_add(*v3);
        *v3 = v3.rotate_left(16);
        *v3 ^= *v2;
        *v0 = v0.wrapping_add(*v3);
        *v3 = v3.rotate_left(21);
        *v3 ^= *v0;
        *v2 = v2.wrapping_add(*v1);
        *v1 = v1.rotate_left(17);
        *v1 ^= *v2;
        *v2 = v2.rotate_left(32);
    }
    let mut st = [
        k0 ^ 0x736f_6d65_7073_6575,
        k1 ^ 0x646f_7261_6e64_6f6d,
        k0 ^ 0x6c79_6765_6e65_7261,
        k1 ^ 0x7465_6462_7974_6573,
    ];
    let m = (4u64 << 56) | v_le32(v);
    st[3] ^= m;
    sipround(&mut st);
    st[0] ^= m;
    st[2] ^= 0xff;
    sipround(&mut st);
    sipround(&mut st);
    sipround(&mut st);
    st[0] ^ st[1] ^ st[2] ^ st[3]
}

#[inline(always)]
fn v_le32(v: u32) -> u64 {
    u64::from(v.to_le_bytes()[0])
        | (u64::from(v.to_le_bytes()[1]) << 8)
        | (u64::from(v.to_le_bytes()[2]) << 16)
        | (u64::from(v.to_le_bytes()[3]) << 24)
}

/// Byte stride of each `FunctionResult` record in the outer target-probe loop.
pub const SHOT_RECORD_STRIDE: usize = 32;

/// Returns the exact outer-loop iteration count when `end - start` is a multiple of 32.
#[must_use]
pub fn shot_record_iterations(start: usize, end: usize) -> Option<usize> {
    let n = end.wrapping_sub(start) / SHOT_RECORD_STRIDE;
    if end.wrapping_sub(start) % SHOT_RECORD_STRIDE == 0 {
        Some(n)
    } else {
        None
    }
}

/// Early-exit predicate for skipping self-owned buckets or empty life tables.
#[must_use]
pub fn shot_bucket_skip(v_key: u32, record_key: u32, other_table_items: usize) -> bool {
    v_key == record_key || other_table_items == 0
}

/// Returns the inner distance-reduction iteration count for a trajectory of length `len`.
#[must_use]
pub fn shot_reduction_iterations(len: usize) -> usize {
    len
}

/// Returns the worst-case binary-search step count over a trajectory of length `len`.
#[must_use]
pub fn shot_binary_search_max_steps(len: usize) -> u32 {
    if len < 3 {
        return 0;
    }
    let mut lo = 0usize;
    let mut hi = len - 1;
    let mut steps = 0u32;
    while hi > lo + 1 {
        let mid = lo + (hi - lo) / 2;
        if hi - mid >= mid - lo {
            lo = mid;
        } else {
            hi = mid;
        }
        steps += 1;
    }
    steps
}

/// Returns whether a contact vector of length `len` enters the sorting pass (`len >= 2`).
#[must_use]
pub fn shot_result_gate(len: usize) -> bool {
    len >= 2
}

/// Total byte size copied when appending `count` `FunctionResult` records into the result vector.
#[must_use]
pub fn s7_append_bytes(count: usize) -> usize {
    count * std::mem::size_of::<crate::graphwar_shot_calculator::FunctionResult>()
}

/// Returns whether obstacle clipping and cratering are bypassed.
#[must_use]
pub fn s9_takes_bypass(config_enabled: bool) -> bool {
    !config_enabled
}

/// Returns whether the contact result vector triggers sorting (`len >= 2`).
#[must_use]
pub fn s11_moves_result_vec(len: usize) -> bool {
    shot_result_gate(len)
}
