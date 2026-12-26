//! Read pending crash reports on the main thread. Upload only when enabled.

/// Godot virtual path where panic logs are persisted.
pub const CRASH_LOG_PATH: &str = "user://crash_log.txt";

/// Default TCP port of the crash report collector.
pub const CRASH_REPORT_PORT: u16 = 42972;

/// URL returning the global directory server socket address.
pub const GLOBAL_SERVER_URL: &str = "https://graphwar.com/graphwar_II_ip.txt";

/// Snake-case CLI argument identifier for overriding the crash report server address.
pub const CLI_ARG_SNAKE: &str = "crash_report_address";
/// Placeholder value name shown in CLI help output.
pub const CLI_VALUE_NAME: &str = "CRASH_REPORT_ADDRESS";
/// Kebab-case CLI flag alias.
pub const CLI_ARG_KEBAB: &str = "crash-report-address";

/// Timestamp format template present in binary string data.
pub const TIMESTAMP_FORMAT: &str = "%Y-%m-%d %H:%M:%S";

/// Indicates that [`GraphwarCrashReporter::clear_report`] truncates the log file to zero bytes.
pub const CLEAR_WRITES_EMPTY: bool = true;

/// Status and error message prefixes used by the crash reporter thread.
pub const MESSAGES: [&str; 5] = [
    "Crash report pending but no crash report server address is available.",
    "Failed to connect to crash report server at ",
    "Failed to send crash report to ",
    "Crash report sent to ",
    "Failed to clear crash log at ",
];

/// Error prefixes logged when parsing an explicit or remote crash-report socket address fails.
pub const PARSE_MESSAGES: [&str; 2] = [
    "Failed to parse --crash_report_address: ",
    "Failed to parse global server address for crash reporting: ",
];

/// Stateless namespace for resolving the crash server address, uploading pending logs, and clearing them.
pub struct GraphwarCrashReporter;

/// Format template pieces for [`clear_report_error_message`].
pub const CLEAR_FAILED_PIECES: [&str; 3] = ["Failed to clear crash log at ", ": ", "."];

/// Format template pieces for [`clear_report_log_line`].
pub const CLEAR_LOG_PIECES: [&str; 3] = ["[", "] src/graphwar_crash_reporter.rs:100 - ", "\n"];

/// Failure stage while fetching the global server directory text.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DirectoryError {
    Get,
    Text,
}

/// Output boundary for crash-reporter logging and log-file truncation.
pub trait ReportOutput {
    fn log(&mut self, line: u32, message: &str) {
        println!(
            "[{}] src/graphwar_crash_reporter.rs:{line} - {message}",
            chrono::Utc::now()
        );
    }

    fn outcome(&mut self, outcome: SenderOutcome, target: &str, detail: &str) {
        self.log(
            outcome.source_line(),
            &sender_message(outcome, target, detail),
        );
    }

    fn write_file(&mut self, path: &str, contents: &[u8]) -> std::io::Result<()> {
        std::fs::write(path, contents)
    }
}

/// Worker-thread I/O boundary for HTTP directory lookup and TCP report delivery.
pub trait ReportWorker: ReportOutput {
    type Connection: std::io::Write;

    fn directory_text(&mut self, url: &str) -> Result<String, DirectoryError>;
    fn connect_timeout(
        &mut self,
        address: std::net::SocketAddr,
        timeout: std::time::Duration,
    ) -> std::io::Result<Self::Connection>;
}

/// Main-thread host boundary for reading `user://crash_log.txt` and spawning the upload worker.
pub trait ReportHost {
    type File;
    type Worker: ReportWorker;

    fn open(&mut self, path: &str, mode: i64) -> Option<Self::File>;
    fn read_as_text(&mut self, file: &mut Self::File) -> String;
    fn close(&mut self, file: &mut Self::File);
    fn globalize_path(&mut self, path: &str) -> String;
    fn spawn(&mut self, job: impl FnOnce(&mut Self::Worker) + Send + 'static);
}

#[cfg(feature = "gdext-bindings")]
impl ReportOutput for GraphwarCrashReporter {}

#[cfg(feature = "gdext-bindings")]
impl ReportWorker for GraphwarCrashReporter {
    type Connection = std::net::TcpStream;

    fn directory_text(&mut self, url: &str) -> Result<String, DirectoryError> {
        reqwest::blocking::get(url)
            .map_err(|_| DirectoryError::Get)?
            .text()
            .map_err(|_| DirectoryError::Text)
    }

    fn connect_timeout(
        &mut self,
        address: std::net::SocketAddr,
        timeout: std::time::Duration,
    ) -> std::io::Result<Self::Connection> {
        std::net::TcpStream::connect_timeout(&address, timeout)
    }
}

#[cfg(feature = "gdext-bindings")]
impl ReportHost for GraphwarCrashReporter {
    type File = godot::obj::Gd<godot::classes::FileAccess>;
    type Worker = Self;

    fn open(&mut self, path: &str, mode: i64) -> Option<Self::File> {
        use godot::classes::{file_access::ModeFlags, FileAccess};
        debug_assert_eq!(mode, FILE_ACCESS_READ);
        FileAccess::open(path, ModeFlags::READ)
    }

    fn read_as_text(&mut self, file: &mut Self::File) -> String {
        file.get_as_text().to_string()
    }

    fn close(&mut self, file: &mut Self::File) {
        file.close();
    }

    fn globalize_path(&mut self, path: &str) -> String {
        use godot::classes::ProjectSettings;
        use godot::obj::Singleton;
        ProjectSettings::singleton().globalize_path(path).to_string()
    }

    fn spawn(&mut self, job: impl FnOnce(&mut Self::Worker) + Send + 'static) {
        let handle = std::thread::spawn(move || job(&mut Self));
        // Retain the handle until the worker finishes or the extension unloads.
        crate::_scaffold::bot_workers::WORKERS.retire(handle);
    }
}

impl GraphwarCrashReporter {
    #[cfg(feature = "gdext-bindings")]
    pub fn send_pending_report(address: Option<std::net::SocketAddr>) {
        // Reports can contain personal paths and travel over plain TCP.
        match std::env::var("GW2_CRASH_REPORTS").as_deref() {
            Ok("direct") if address.is_some() => (),
            Ok("global") => (),
            _ => return,
        }
        Self::send_pending_report_with(&mut Self, address);
    }

    /// Fetches [`GLOBAL_SERVER_URL`], parses the returned `SocketAddr`, and replaces its port with [`CRASH_REPORT_PORT`].
    pub fn resolve_default_address(worker: &mut impl ReportWorker) -> Option<std::net::SocketAddr> {
        use std::net::SocketAddr;
        let body = match worker.directory_text(GLOBAL_SERVER_URL) {
            Ok(body) => body,
            Err(error) => {
                let line = match error {
                    DirectoryError::Get => 92,
                    DirectoryError::Text => 87,
                };
                worker.log(
                    line,
                    "Failed to get global server address for crash reporting.",
                );
                return None;
            }
        };
        // Log the untrimmed response body if SocketAddr parsing fails.
        match body.trim().parse::<SocketAddr>() {
            // Reconstruct SocketAddr from IP + CRASH_REPORT_PORT (clearing IPv6 flowinfo and scope_id).
            Ok(addr) => Some(SocketAddr::new(addr.ip(), CRASH_REPORT_PORT)),
            Err(_) => {
                worker.log(82, &format!("{}{body}.", PARSE_MESSAGES[1]));
                None
            }
        }
    }

    /// Truncates `path` to an empty file, logging an error if writing fails.
    pub fn clear_report(path: &str, output: &mut impl ReportOutput) {
        if let Err(error) = output.write_file(path, &[]) {
            output.outcome(SenderOutcome::ClearFailed, path, &format!("{error:?}"));
        }
    }

    /// Reads [`CRASH_LOG_PATH`] and, if non-whitespace content exists, spawns a worker thread to upload and clear it.
    #[inline]
    pub fn send_pending_report_with(host: &mut impl ReportHost, address: Option<std::net::SocketAddr>) {
        use std::io::Write;
        let Some(mut file) = host.open(CRASH_LOG_PATH, FILE_ACCESS_READ) else {
            return;
        };
        let text = host.read_as_text(&mut file);
        host.close(&mut file);
        if text.trim().is_empty() {
            return;
        }
        let path = host.globalize_path(CRASH_LOG_PATH);
        host.spawn(move |worker| {
            let Some(address) = address.or_else(|| Self::resolve_default_address(worker)) else {
                worker.log(54, MESSAGES[0]);
                return;
            };
            let timeout = std::time::Duration::from_secs(10);
            let mut socket = match worker.connect_timeout(address, timeout) {
                Ok(socket) => socket,
                Err(error) => {
                    worker.outcome(
                        SenderOutcome::ConnectFailed,
                        &address.to_string(),
                        &format!("{error:?}"),
                    );
                    return;
                }
            };
            if let Err(error) = socket.write_all(text.as_bytes()) {
                worker.outcome(
                    SenderOutcome::SendFailed,
                    &address.to_string(),
                    &format!("{error:?}"),
                );
                return;
            }
            worker.outcome(SenderOutcome::Sent, &address.to_string(), "");
            Self::clear_report(&path, worker);
        });
    }
}

/// Formats the failure message produced when truncating the crash log fails.
pub fn clear_report_error_message(path: &str, error: &str) -> String {
    let p = CLEAR_FAILED_PIECES;
    format!("{}{}{}{}{}", p[0], path, p[1], error, p[2])
}

/// Formats the full log line emitted by [`GraphwarCrashReporter::clear_report`] on error.
pub fn clear_report_log_line(timestamp: &str, message: &str) -> String {
    let p = CLEAR_LOG_PIECES;
    format!("{}{}{}{}{}", p[0], timestamp, p[1], message, p[2])
}

/// Godot `FileAccess::ModeFlags::READ` flag value.
pub const FILE_ACCESS_READ: i64 = 1;

/// Outcome variants logged by the background report-sender thread.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SenderOutcome {
    /// Report uploaded successfully.
    Sent,
    /// Socket `write_all` failed.
    SendFailed,
    /// TCP connection timed out or was refused.
    ConnectFailed,
    /// Truncating the local crash log file after upload failed.
    ClearFailed,
}

impl SenderOutcome {
    /// Original source line number embedded in the corresponding log prefix.
    pub const fn source_line(self) -> u32 {
        match self {
            SenderOutcome::Sent => 62,
            SenderOutcome::SendFailed => 65,
            SenderOutcome::ConnectFailed => 68,
            SenderOutcome::ClearFailed => 100,
        }
    }
}

/// Formats the log message body for `outcome`.
pub fn sender_message(outcome: SenderOutcome, addr: &str, detail: &str) -> String {
    match outcome {
        SenderOutcome::Sent => format!("Crash report sent to {addr}."),
        SenderOutcome::SendFailed => format!("Failed to send crash report to {addr}: {detail}."),
        SenderOutcome::ConnectFailed => {
            format!("Failed to connect to crash report server at {addr}: {detail}.")
        }
        SenderOutcome::ClearFailed => clear_report_error_message(addr, detail),
    }
}

/// Formats the timestamped log line `"[{timestamp}] src/graphwar_crash_reporter.rs:{line} - {message}\n"`.
pub fn sender_log_line(timestamp: &str, outcome: SenderOutcome, message: &str) -> String {
    format!(
        "[{}] src/graphwar_crash_reporter.rs:{} - {}\n",
        timestamp,
        outcome.source_line(),
        message
    )
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_crash_reporter__clear_report_tests.rs"]
mod clear_report_tests;

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_crash_reporter__send_pending_report_tests.rs"]
mod send_pending_report_tests;
