//! HTTP debug log server (`GraphwarLogger`) and thread-local global logger.
//! Serves accumulated log lines over `GET /log` on an IPv4 listener.

use std::cell::RefCell;
use std::rc::Rc;
use tiny_http::{Response, Server};

pub const DEFAULT_LOGGER_PORT: u16 = 46868;
pub const CLI_ARG_SNAKE: &str = "logger_port";
pub const CLI_VALUE_NAME: &str = "LOGGER_PORT";
pub const CLI_ARG_KEBAB: &str = "logger-port";
pub const CLI_HELP: &str = "Port used for the debug logger";

thread_local! {
    /// Thread-local handle to the active debug logger instance.
    static GLOBAL_LOGGER: RefCell<Option<Rc<RefCell<GraphwarLogger>>>> = RefCell::new(None);
}

/// Installs the global debug logger for the current thread.
pub fn set_global_logger(logger: Rc<RefCell<GraphwarLogger>>) {
    GLOBAL_LOGGER.with(|slot| *slot.borrow_mut() = Some(logger));
}

/// Drops the engine thread's strong reference before the extension is unloaded.
#[cfg(feature = "gdext-bindings")]
pub(crate) fn clear_global_logger() {
    let _ = GLOBAL_LOGGER.try_with(|slot| slot.borrow_mut().take());
}

/// Appends a UTC-timestamped line to the global logger, dropping the message on borrow conflict.
pub fn log_global(message: String) {
    GLOBAL_LOGGER.with(|slot| {
        let Ok(borrow) = slot.try_borrow() else {
            return;
        };
        let Some(logger) = borrow.as_ref() else {
            return;
        };
        let Ok(mut log) = logger.try_borrow_mut() else {
            return;
        };
        log.log(format!("[{}] {message}", chrono::Utc::now()));
    });
}

/// HTTP debug logger storing the server before buffered lines so drop order matches 2.0.60.
pub struct GraphwarLogger {
    server: Server,
    lines: Vec<String>,
}

impl GraphwarLogger {
    /// Returns `(field_name, byte_offset, byte_size)` for layout truth verification.
    pub const fn field_layout() -> [(&'static str, usize, usize); 2] {
        use std::mem::{offset_of, size_of};
        [
            ("lines", offset_of!(Self, lines), size_of::<Vec<String>>()),
            ("server", offset_of!(Self, server), size_of::<Server>()),
        ]
    }
    /// Binds an HTTP server on `0.0.0.0:{port}`, falling back to an OS-assigned port if busy.
    pub fn new(port: u16) -> Self {
        let server = Server::http(format!("0.0.0.0:{port}"))
            .or_else(|_| Server::http("0.0.0.0:0"))
            .unwrap();
        Self {
            lines: Vec::new(),
            server,
        }
    }

    /// Appends a pre-formatted log line.
    pub fn log(&mut self, line: String) {
        self.lines.push(line);
    }

    /// Drains pending HTTP requests, serving newline-joined log lines at `/log` and `400` otherwise.
    pub fn process(&mut self) {
        while let Ok(Some(request)) = self.server.try_recv() {
            if request.url() == "/log" {
                let mut body = String::new();
                for line in &self.lines {
                    body.push_str(line);
                    body.push('\n');
                }
                let _ = request.respond(Response::from_string(body));
            } else {
                let _ = request.respond(Response::empty(400));
            }
        }
    }

    /// Returns the buffered log lines without consuming them.
    pub fn lines(&self) -> &[String] {
        &self.lines
    }

    pub fn local_addr(&self) -> std::net::SocketAddr {
        self.server.server_addr().to_ip().expect("IPv4 logger")
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_logger.rs"]
mod tests;
