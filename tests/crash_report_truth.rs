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
}

fn denied() -> io::Error {
    io::Error::from_raw_os_error(13)
}

struct Socket {
    calls: Calls,
    text: String,
    fail: bool,
}

impl io::Write for Socket {
    fn write(&mut self, data: &[u8]) -> io::Result<usize> {
        self.calls.borrow_mut().push("write");
        assert_eq!(self.text.as_bytes(), data);
        if self.fail {
            Err(denied())
        } else {
            Ok(data.len())
        }
    }

    fn flush(&mut self) -> io::Result<()> {
        panic!("unexpected flush")
    }
}

impl Drop for Socket {
    fn drop(&mut self) {
        self.calls.borrow_mut().push("drop");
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
        };
        GraphwarCrashReporter::send_pending_report(&mut host, address);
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
