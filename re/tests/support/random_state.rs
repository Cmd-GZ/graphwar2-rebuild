//! Test-only probe for the current toolchain. Never inspect a container's raw storage.
use std::collections::hash_map::RandomState;

/// Self-calibrating reader for the current thread's `RandomState::new::KEYS` `(k0, k1)` state.
///
/// Creates two consecutive `RandomState` values to discover which 8-byte lane increments by `+1`
/// (`k0`) and which remains invariant (`k1`), avoiding any assumption about struct field layout.
pub(crate) struct ThreadHashProbe {
    k0_lane: usize,
    k1: u64,
}

impl ThreadHashProbe {
    fn words(rs: RandomState) -> [u64; 2] {
        assert_eq!(std::mem::size_of::<RandomState>(), 16);
        // SAFETY: `RandomState` is two `u64` SipHash keys `(k0, k1)` with no padding or drop glue.
        unsafe { std::mem::transmute::<RandomState, [u64; 2]>(rs) }
    }

    pub(crate) fn calibrate() -> Self {
        let a = Self::words(RandomState::new());
        let b = Self::words(RandomState::new());
        if b[0] == a[0].wrapping_add(1) && b[1] == a[1] {
            Self { k0_lane: 0, k1: a[1] }
        } else if b[1] == a[1].wrapping_add(1) && b[0] == a[0] {
            Self { k0_lane: 1, k1: a[0] }
        } else {
            panic!("failed to calibrate RandomState k0 lane");
        }
    }

    /// Consumes one `RandomState::new()` and returns the `k0` value it received.
    pub(crate) fn next_k0(&self) -> u64 {
        self.ordinal(&RandomState::new())
    }

    pub(crate) fn ordinal(&self, state: &RandomState) -> u64 {
        let w = Self::words(state.clone());
        assert!(w[1 - self.k0_lane] == self.k1, "thread-local k1 changed");
        w[self.k0_lane]
    }
}
