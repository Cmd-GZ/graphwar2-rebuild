//! Linux 0x4c5fa0 -> worker 0x438220 -> 0x4c6520 / 0x4c5e60.
//! All file operations and socket writes below are in memory.
use gw2_rebuild::graphwar_crash_reporter::{
    DirectoryError, GraphwarCrashReporter, ReportHost, ReportOutput, ReportWorker,
};
use serde_json::{json, Value};
use std::{cell::RefCell, io, net::SocketAddr, rc::Rc, time::Duration};

type Calls = Rc<RefCell<Vec<&'static str>>>;

struct Host {
    row: Value,
    calls: Calls,
    logs: Vec<(u32, String)>,
    sent: Rc<RefCell<Vec<u8>>>,
    remaining: Value,
}

fn denied() -> io::Error {
    io::Error::from_raw_os_error(13)
}

struct Socket {
    calls: Calls,
    text: String,
    fail: bool,
    attempts: Option<std::vec::IntoIter<[i64; 2]>>,
    sent: Rc<RefCell<Vec<u8>>>,
}

impl io::Write for Socket {
    fn write(&mut self, data: &[u8]) -> io::Result<usize> {
        self.calls.borrow_mut().push("write");
        let mut sent = self.sent.borrow_mut();
        assert_eq!(&self.text.as_bytes()[sent.len()..], data);
        if self.fail {
            return Err(denied());
        }
        let count = if let Some(script) = &mut self.attempts {
            let [wanted, result] = script.next().expect("unexpected write");
            assert_eq!(wanted as usize, data.len());
            match result {
                -4 => return Err(io::ErrorKind::Interrupted.into()),
                -13 => return Err(denied()),
                n => usize::try_from(n).unwrap(),
            }
        } else {
            data.len()
        };
        sent.extend_from_slice(&data[..count]);
        Ok(count)
    }

    fn flush(&mut self) -> io::Result<()> {
        panic!("unexpected flush")
    }
}

impl Drop for Socket {
    fn drop(&mut self) {
        self.calls.borrow_mut().push("drop");
        if let Some(script) = &self.attempts {
            assert_eq!(script.len(), 0);
        }
    }
}

impl ReportOutput for Host {
    fn log(&mut self, line: u32, message: &str) {
        self.calls.borrow_mut().push("log");
        self.logs.push((line, message.into()));
    }

    fn write_file(&mut self, path: &str, data: &[u8]) -> io::Result<()> {
        self.calls.borrow_mut().push("clear");
        assert_eq!(path, self.row["cleared"]);
        assert!(data.is_empty());
        if self.row["error"] == "clear" {
            Err(denied())
        } else {
            self.remaining = json!("");
            Ok(())
        }
    }
}

impl ReportWorker for Host {
    type Connection = Socket;

    fn directory_text(&mut self, url: &str) -> Result<String, DirectoryError> {
        self.calls.borrow_mut().push("get");
        assert_eq!(url, self.row["url"]);
        if self.row["error"] == "get" {
            return Err(DirectoryError::Get);
        }
        self.calls.borrow_mut().push("text");
        if self.row["error"] == "text" {
            return Err(DirectoryError::Text);
        }
        Ok(self.row["body"].as_str().unwrap().into())
    }

    fn connect_timeout(&mut self, address: SocketAddr, timeout: Duration) -> io::Result<Socket> {
        self.calls.borrow_mut().push("connect");
        assert_eq!(address.to_string(), self.row["target"]);
        assert_eq!(timeout.as_secs(), self.row["seconds"]);
        assert_eq!(timeout.subsec_nanos(), self.row["nanos"]);
        if self.row["error"] == "connect" {
            return Err(denied());
        }
        Ok(Socket {
            calls: self.calls.clone(),
            text: self.row["written"].as_str().unwrap().into(),
            fail: self.row["error"] == "write",
            attempts: serde_json::from_value::<Option<Vec<[i64; 2]>>>(self.row["attempts"].clone())
                .unwrap()
                .map(Vec::into_iter),
            sent: self.sent.clone(),
        })
    }
}

impl ReportHost for Host {
    type File = String;
    type Worker = Self;

    fn open(&mut self, path: &str, mode: i64) -> Option<Self::File> {
        self.calls.borrow_mut().push("open");
        assert_eq!(path, self.row["file"]);
        assert_eq!(mode, self.row["mode"]);
        self.row["text"].as_str().map(str::to_owned)
    }

    fn read_as_text(&mut self, file: &mut String) -> String {
        self.calls.borrow_mut().push("read");
        file.clone()
    }

    fn close(&mut self, _: &mut String) {
        self.calls.borrow_mut().push("close");
    }

    fn globalize_path(&mut self, path: &str) -> String {
        self.calls.borrow_mut().push("globalize");
        assert_eq!(path, self.row["file"]);
        self.row["path"].as_str().unwrap().into()
    }

    fn spawn(&mut self, job: impl FnOnce(&mut Self::Worker) + Send + 'static) {
        self.calls.borrow_mut().push("spawn");
        // The spawn-error fixture stops at the OS boundary before any worker runs.
        if self.row["case"] == "spawn_failed" {
            return;
        }
        if !self.row["before_worker"].is_null() {
            self.remaining = self.row["before_worker"].clone();
        }
        job(self);
    }
}

#[test]
fn original_pending_report_captures_and_failure_branches() {
    for line in include_str!("../fixtures/crash_report_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let address = row["override"].as_str().map(|s| s.parse().unwrap());
        // Only compare calls crossing the I/O boundary, not internal parser instructions.
        let calls: Vec<_> = row["calls"]
            .as_array()
            .unwrap()
            .iter()
            .map(|s| s.as_str().unwrap())
            .filter(|s| !matches!(*s, "resolve" | "trim" | "parse"))
            .collect();
        let mut host = Host {
            row: row.clone(),
            calls: Calls::default(),
            logs: Vec::new(),
            sent: Default::default(),
            remaining: row["text"].clone(),
        };
        GraphwarCrashReporter::send_pending_report_with(&mut host, address);
        assert_eq!(*host.calls.borrow(), calls, "{line}");
        let mut logs = row["logs"].clone();
        // The guest uses Linux EACCES and English strerror. Only adapt the operating
        // system's error payload when the host reports a different locale or platform.
        for item in logs.as_array_mut().unwrap() {
            item[1] = json!(item[1].as_str().unwrap().replace(
                r#"Os { code: 13, kind: PermissionDenied, message: "Permission denied" }"#,
                &format!("{:?}", denied()),
            ));
        }
        assert_eq!(json!(host.logs), logs, "{line}");
    }
}

#[test]
fn startup_arguments_partial_writes_and_concurrent_append() {
    use gw2_rebuild::graphwar_root_node::{user_args_from, Args};
    use std::fmt::Write;

    let rows = include_str!("../fixtures/crash_startup_truth.jsonl");
    assert_eq!(rows.lines().count(), 19);
    for line in rows.lines() {
        let mut row: Value = serde_json::from_str(line).unwrap();
        let mut args = vec!["Graphwar.x86_64".to_owned(), "--".to_owned()];
        args.extend(serde_json::from_value::<Vec<String>>(row["args"].clone()).unwrap());
        let mut logs = vec![];
        let opts = Args::startup_from(user_args_from(args), |_, msg| logs.push(msg));
        assert_eq!(json!(logs), row["init_logs"], "{line}");
        assert_eq!(json!(opts.crash_report_address), row["override"], "{line}");

        // Replay only the observed I/O results. The uploader must derive the
        // request, suffix of every retry, order of operations and final bytes.
        row["error"] = json!(match row["case"].as_str().unwrap() {
            "get_failed" => "get",
            "text_failed" => "text",
            "connect_failed" => "connect",
            "clear_failed" => "clear",
            _ => "",
        });
        row["written"] = row["text"].clone();
        row["cleared"] = row["path"].clone();
        let mut host = Host {
            row: row.clone(),
            calls: Calls::default(),
            logs: Vec::new(),
            sent: Default::default(),
            remaining: row["text"].clone(),
        };
        GraphwarCrashReporter::send_pending_report_with(&mut host, opts.crash_report_address);
        let mut hex = String::new();
        for byte in host.sent.borrow().iter() {
            write!(hex, "{byte:02x}").unwrap();
        }
        assert_eq!(hex, row["sent_hex"], "{line}");
        assert_eq!(host.remaining, row["remaining"], "{line}");
        let mut stdout = String::new();
        for (n, message) in host.logs {
            writeln!(
                stdout,
                "[2026-01-01 00:00:00.123 UTC] src/graphwar_crash_reporter.rs:{n} - {message}"
            )
            .unwrap();
        }
        let expected = row["stdout"]
            .as_array()
            .unwrap()
            .iter()
            .map(|s| s.as_str().unwrap())
            .collect::<String>()
            .replace(
                r#"Os { code: 13, kind: PermissionDenied, message: "Permission denied" }"#,
                &format!("{:?}", denied()),
            );
        assert_eq!(stdout, expected, "{line}");

        // One println! may make multiple writes when a directory response embeds a newline.
        let mut calls = Vec::new();
        let mut log_count = 0;
        for op in row["calls"].as_array().unwrap() {
            match op.as_str().unwrap() {
                name @ ("open" | "read" | "close" | "globalize" | "spawn" | "get" | "text"
                | "connect" | "clear") => calls.push(name),
                "send" => calls.push("write"),
                "drop_socket" => calls.push("drop"),
                "print" => {
                    if row["stdout"][log_count].as_str().unwrap().starts_with('[') {
                        calls.push("log");
                    }
                    log_count += 1;
                }
                _ => (),
            }
        }
        assert_eq!(*host.calls.borrow(), calls, "{line}");
    }
}
