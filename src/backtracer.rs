//! Backtrace output and the process-wide panic log hook.

use crate::graphwar_version::graphwar_version_get_full_version;
use std::{fs, panic, sync::OnceLock, thread};

pub use crate::graphwar_crash_reporter::CRASH_LOG_PATH as USER_LOG_PATH;

static CRASH_LOG_PATH: OnceLock<String> = OnceLock::new();
static OS_NAME: OnceLock<String> = OnceLock::new();

pub const THREAD_NAME_FALLBACK: &str = "<unnamed>";
pub const OS_NAME_FALLBACK: &str = "unknown";
pub const PANIC_LOG_CAP: usize = 10240;

#[cfg(target_os = "linux")]
pub(crate) extern "C" fn handle_interrupt(signal: libc::c_int) {
    println!("Signal {signal}");
    let trace = std::backtrace::Backtrace::force_capture();
    println!("Backtrace: {trace}");
}

pub struct Backtracer;

// Keep the captured hook local to each installer.
macro_rules! chain_panic_hook {
    () => {
        let previous = panic::take_hook();
        panic::set_hook(Box::new(move |info| {
            let current = thread::current();
            let timestamp = chrono::Utc::now();
            let line = panic_log_line(&timestamp.to_string(), current.name(), &info.to_string());
            if let Some(path) = CRASH_LOG_PATH.get() {
                let text = fs::read_to_string(path).unwrap_or_default();
                if let Some(output) = append(text, &line, || {
                    version_line(
                        &graphwar_version_get_full_version(),
                        OS_NAME.get().map(String::as_str),
                    )
                }) {
                    let _ = fs::write(path, output);
                }
            }
            previous(info);
        }));
    };
}

impl Backtracer {
    #[cfg(feature = "gdext-bindings")]
    pub fn install_panic_log_hook() {
        use godot::classes::{Os, ProjectSettings};
        use godot::obj::Singleton;

        let path = ProjectSettings::singleton()
            .globalize_path(USER_LOG_PATH)
            .to_string();
        let _ = CRASH_LOG_PATH.set(path);
        let _ = OS_NAME.set(Os::singleton().get_name().to_string());
        chain_panic_hook!();
    }

    /// Chain the previous hook using the first resolved path and system name.
    #[inline]
    pub fn install_panic_log_hook_with(path: String, os_name: String) {
        let _ = CRASH_LOG_PATH.set(path);
        let _ = OS_NAME.set(os_name);

        chain_panic_hook!();
    }
}

/// Formats a single panic log entry for a UTC timestamp, optional thread name, and panic payload.
pub fn panic_log_line(timestamp: &str, thread_name: Option<&str>, info: &str) -> String {
    let name = thread_name.unwrap_or(THREAD_NAME_FALLBACK);
    format!("[{timestamp}] PANIC in thread '{name}': {info}\n")
}

/// Formats the header line recording the game version and operating system.
pub fn version_line(full_version: &str, os_name: Option<&str>) -> String {
    let os = os_name.unwrap_or(OS_NAME_FALLBACK);
    format!("Graphwar version: {full_version} ({os})\n")
}

fn append(mut text: String, line: &str, header: impl FnOnce() -> String) -> Option<String> {
    // Only prepend the version header when the existing log is empty.
    if text.is_empty() {
        text.push_str(&header());
    }
    if text.len() >= PANIC_LOG_CAP {
        return None;
    }
    text.push_str(line);
    // Truncate at a valid UTF-8 character boundary within the byte cap.
    if text.len() > PANIC_LOG_CAP {
        text.truncate(text.floor_char_boundary(PANIC_LOG_CAP));
    }
    Some(text)
}

/// Appends a panic entry to `existing`, inserting `version` only when `existing` is empty.
pub fn merged_panic_log(existing: &str, version: &str, panic: &str) -> Option<String> {
    append(existing.to_owned(), panic, || version.to_owned())
}
