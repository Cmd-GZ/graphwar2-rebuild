//! Deadline views for diagnostics and offline event checks.

use crate::graphwar_turn_manager::GraphwarTurnManager;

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
