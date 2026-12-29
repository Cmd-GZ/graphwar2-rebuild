//! Reverse-engineering audit metadata for `graphwar_life_manager`.

/// Discriminant byte representing `Option<bool>::None` when an entity is absent from `alive`.
pub const MISSING_STATE: u8 = 2;

/// Turn-rotation liveness check: only `Some(true)` (odd low bit) counts as alive and able to fire.
pub const fn is_alive_byte(state: u8) -> bool {
    state & 1 != 0
}

/// Entity-ring draw gate: excludes only `Some(false)` (`0`), allowing `None` ([`MISSING_STATE`]).
pub const fn is_drawable_alive_byte(state: u8) -> bool {
    state != 0
}
