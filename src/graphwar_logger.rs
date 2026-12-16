//! 调试日志服务。原版 Linux 2.0.60 与 Android 2.0.60 的入口分别为
//! `new` 0x44dd60 / 0x45bce0、`log` 0x44dcf0 / 0x45bc5c、`process` 0x44e390 / 0x45c208。
//!
//! 〔观测〕前 24 字节是三字长元素的 Vec，+24 是 tiny_http::Server。
//! 0x44e4f5..0x44e612 顺序拼接字符串，每个元素后写一个 LF，未修改原 Vec。
//! 〔推断〕元素取 String。Android 的 RawVec<OsString>::grow_one 同时可供
//! 等布局实例共用，单凭扩容入口无法确认泛型。见 tools/logger_oracle.py。
//!
//! 〔观测〕原版监听全部 IPv4 接口。/log 可能包含用户本机路径，未见鉴权。

use std::cell::RefCell;
use std::rc::Rc;
use tiny_http::{Response, Server};

pub const DEFAULT_LOGGER_PORT: u16 = 46868;
pub const CLI_ARG_SNAKE: &str = "logger_port";
pub const CLI_VALUE_NAME: &str = "LOGGER_PORT";
pub const CLI_ARG_KEBAB: &str = "logger-port";
pub const CLI_HELP: &str = "Port used for the debug logger";

thread_local! {
    /// Linux 0x3a2854..0x3a2868 复制强引用。Mac v0 给出 LocalKey 的完整类型。
    static GLOBAL_LOGGER: RefCell<Option<Rc<RefCell<GraphwarLogger>>>> = RefCell::new(None);
}

/// 2.0.60 Mac v0 标明 set_global_logger::{closure#0}，Linux 0x3b6c70。
pub fn set_global_logger(logger: Rc<RefCell<GraphwarLogger>>) {
    GLOBAL_LOGGER.with(|slot| *slot.borrow_mut() = Some(logger));
}

/// Drop the engine thread's strong reference before the extension is unloaded.
#[cfg(feature = "gdext-bindings")]
pub(crate) fn clear_global_logger() {
    let _ = GLOBAL_LOGGER.try_with(|slot| slot.borrow_mut().take());
}

/// Linux 0x3b6b20。外层读取和内层写入分别检查，借用冲突不排队重试。
pub fn log_global(message: &str) {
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

pub struct GraphwarLogger {
    lines: Vec<String>,
    server: Server,
}

impl GraphwarLogger {
    /// 0x44dd98、0x44dfab。端口为 0 或首选端口占用时由系统分配。
    pub fn new(port: u16) -> Self {
        let server = Server::http(format!("0.0.0.0:{port}"))
            .or_else(|_| Server::http("0.0.0.0:0"))
            .unwrap();
        Self {
            lines: Vec::new(),
            server,
        }
    }

    /// 调用方决定时间戳、文件和行号。这里原样保存一条消息。
    pub fn log(&mut self, line: String) {
        self.lines.push(line);
    }

    /// 0x44e3b5、0x44e406 两个 try_recv。发送出错仍继续取请求。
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

    /// 复原端检查用。HTTP 读取不会清空或移动这些行。
    pub fn lines(&self) -> &[String] {
        &self.lines
    }

    pub fn local_addr(&self) -> std::net::SocketAddr {
        self.server.server_addr().to_ip().expect("IPv4 logger")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[cfg(feature = "gdext-bindings")]
    #[test]
    fn extension_teardown_drops_the_last_logger_and_is_idempotent() {
        let logger = Rc::new(RefCell::new(GraphwarLogger::new(0)));
        let weak = Rc::downgrade(&logger);
        set_global_logger(logger);
        assert!(weak.upgrade().is_some());
        clear_global_logger();
        assert!(weak.upgrade().is_none());
        clear_global_logger();
        log_global("after shutdown");
    }

    #[test]
    fn thread_slot_conflicts_and_replacement() {
        // The Linux trace supplies both borrow flags. An instance-only test
        // would miss the outer slot and the thread-local strong reference.
        log_global("before init");
        let old = Rc::new(RefCell::new(GraphwarLogger::new(0)));
        set_global_logger(Rc::clone(&old));
        std::thread::spawn(|| log_global("other thread"))
            .join()
            .unwrap();
        let actual = |logger: &RefCell<GraphwarLogger>| {
            logger
                .borrow()
                .lines()
                .iter()
                .map(|line| {
                    let (stamp, message) = line.split_once(" UTC] ").unwrap();
                    assert!(stamp.starts_with('['));
                    format!("[2025-01-01 00:00:00.456 UTC] {message}")
                })
                .collect::<Vec<_>>()
        };
        for line in include_str!("../re/fixtures/logger_truth.jsonl").lines() {
            let row: serde_json::Value = serde_json::from_str(line).unwrap();
            match row["kind"].as_str().unwrap() {
                "global" => {
                    GLOBAL_LOGGER.with(|slot| {
                        let _read = (row["outer"] == 1).then(|| slot.borrow());
                        let _write = (row["outer"] == -1).then(|| slot.borrow_mut());
                        let _inner_read = (row["inner"] == 1).then(|| old.borrow());
                        let _inner_write = (row["inner"] == -1).then(|| old.borrow_mut());
                        log_global("中文\nA");
                    });
                    assert_eq!(row["kept"], serde_json::json!(actual(&old)));
                }
                "replace" => {
                    let new = Rc::new(RefCell::new(GraphwarLogger::new(0)));
                    set_global_logger(Rc::clone(&new));
                    log_global("中文\nA");
                    assert_eq!(
                        row["references"],
                        serde_json::json!([Rc::strong_count(&old), Rc::strong_count(&new)])
                    );
                    assert_eq!(row["previous"], serde_json::json!(actual(&old)));
                    assert_eq!(row["current"], serde_json::json!(actual(&new)));
                }
                _ => {}
            }
        }
    }
}
