//! Scoped execution timer that logs elapsed wall-clock time on drop when it exceeds a threshold.

use std::time::Instant;

/// Minimum elapsed duration in seconds required to trigger automatic logging on drop.
pub const PRINT_THRESHOLD_SECS: f64 = 0.005;

/// RAII timer that prints `"{name}: dt:{elapsed}"` on drop when `always_print` is set or
/// elapsed time strictly exceeds [`PRINT_THRESHOLD_SECS`].
pub struct TimeProbe {
    /// Label printed as the report prefix.
    pub name: String,
    /// Timestamp captured when the probe was created.
    pub start_time: Instant,
    /// If `true`, prints the elapsed time unconditionally on drop.
    pub always_print: bool,
}

impl TimeProbe {
    /// Starts a new timer with the given label.
    pub fn new(name: impl Into<String>, always_print: bool) -> Self {
        Self {
            name: name.into(),
            start_time: Instant::now(),
            always_print,
        }
    }

    /// Returns `true` when `always_print` is enabled or `dt_secs` strictly exceeds [`PRINT_THRESHOLD_SECS`].
    pub fn should_print(&self, dt_secs: f64) -> bool {
        self.always_print || dt_secs > PRINT_THRESHOLD_SECS
    }

    /// Formats the timing report line (without trailing newline) as `"{name}: dt:{dt_secs}"`.
    #[cfg(not(feature = "player-build"))]
    pub fn format_report(&self, dt_secs: f64) -> String {
        format!("{}: dt:{}", self.name, dt_secs)
    }
}

impl Drop for TimeProbe {
    fn drop(&mut self) {
        let dt = self.start_time.elapsed().as_secs_f64();
        if self.should_print(dt) {
            println!("{}: dt:{}", self.name, dt);
        }
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/time_probe.rs"]
mod tests;
