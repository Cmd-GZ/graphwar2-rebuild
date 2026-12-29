//! Turn-mode and deadline helpers for diagnostics and offline event checks.

use crate::graphwar_turn_manager::{GraphwarTurnManager, TurnMode};

impl TurnMode {
    /// Strict decoder accepting only discriminants `0` and `1`.
    pub const fn from_known_byte(b: u8) -> Option<Self> {
        match b {
            0 => Some(TurnMode::SequentialTurns),
            1 => Some(TurnMode::SimultaneousTurns),
            _ => None,
        }
    }

    /// Whether turns advance one player at a time.
    pub const fn is_sequential(self) -> bool {
        matches!(self, TurnMode::SequentialTurns)
    }
}

impl GraphwarTurnManager {
    /// Compatibility for the original raw-word probes.
    #[doc(hidden)]
    pub fn deadline_words(&self) -> (u32, u32) {
        self.get_end_of_turn_tick().words()
    }

    /// The panel checks the low bit. The server requires the full flag to be one.
    pub fn panel_deadline(&self) -> Option<u32> {
        let (flag, tick) = self.get_end_of_turn_tick().words();
        (flag & 1 != 0).then_some(tick)
    }

    #[cfg(test)]
    pub(crate) fn server_deadline(&self) -> Option<u32> {
        let (flag, tick) = self.get_end_of_turn_tick().words();
        (flag == 1).then_some(tick)
    }

    pub fn end_of_turn_payload(&self) -> (u32, u8) {
        let (flag, tick) = self.get_end_of_turn_tick().words();
        let tick = if flag as u8 == 0 { 0 } else { tick };
        (tick, if flag & 1 == 0 { 5 } else { 1 })
    }
}
