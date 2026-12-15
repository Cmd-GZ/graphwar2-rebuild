//! 原版 `src/backtracer.rs`。入口负责保存日志路径和系统名，再安装进程级 panic 钩子。
//! Linux `0x3a2e4f` 和 Android `ready + 0x30` 在补发旧报告之前安装。
//! 复原端把 Godot 查询留在主线程。钩子可以在工作线程运行，只写本地文件。
//! 原版文件行为与回调次序见 `tools/panic_hook_oracle.py`。

use crate::graphwar_version::graphwar_version_get_full_version;
use std::{fs, panic, sync::OnceLock, thread};

pub use crate::graphwar_crash_reporter::CRASH_LOG_PATH as USER_LOG_PATH;

/// Linux 0x9c0dd0 / 0x9c0df0，Android 0x8b4380 / 0x8b43a0。
static CRASH_LOG_PATH: OnceLock<String> = OnceLock::new();
static OS_NAME: OnceLock<String> = OnceLock::new();

pub const THREAD_NAME_FALLBACK: &str = "<unnamed>";
pub const OS_NAME_FALLBACK: &str = "unknown";
pub const PANIC_LOG_CAP: usize = 10240;

pub struct Backtracer;

impl Backtracer {
    /// Linux 0x4b8bd0，Android 0x4becec。传入主线程已解析的路径和系统名。
    /// 两个 OnceLock 只保留第一次的值。每次仍取出上一个钩子，作为闭包的唯一捕获。
    pub fn install_panic_log_hook(path: String, os_name: String) {
        let _ = CRASH_LOG_PATH.set(path);
        let _ = OS_NAME.set(os_name);

        let previous = panic::take_hook();
        // Linux 0x95e660 的末两槽均为 0x4b8fe0。Android 0x85ad38 指向 0x4bf058。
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
            // 0x4b9155 / 0x4bf2e0。超限、读失败或写失败也必须转交同一个 info。
            previous(info);
        }));
    }
}

/// Linux 0x1a01b6，Android 0x17a21e。info 已由 PanicHookInfo::fmt 渲染。
pub fn panic_log_line(timestamp: &str, thread_name: Option<&str>, info: &str) -> String {
    let name = thread_name.unwrap_or(THREAD_NAME_FALLBACK);
    format!("[{timestamp}] PANIC in thread '{name}': {info}\n")
}

/// Linux 0x1a89d9，Android 0x182d1e。
pub fn version_line(full_version: &str, os_name: Option<&str>) -> String {
    let os = os_name.unwrap_or(OS_NAME_FALLBACK);
    format!("Graphwar version: {full_version} ({os})\n")
}

fn append(mut text: String, line: &str, header: impl FnOnce() -> String) -> Option<String> {
    // 0x4b911e / 0x4bf160 按字节长度跳过版本构造。空白与空文件不同。
    if text.is_empty() {
        text.push_str(&header());
    }
    if text.len() >= PANIC_LOG_CAP {
        return None;
    }
    text.push_str(line);
    // 0x4b92ea / 0x4bf268。只保留能完整落在上限之内的 UTF-8 字符。
    if text.len() > PANIC_LOG_CAP {
        text.truncate(text.floor_char_boundary(PANIC_LOG_CAP));
    }
    Some(text)
}

/// 用显式版本行对照二进制样本。已有内容时不重复插入版本行。
pub fn merged_panic_log(existing: &str, version: &str, panic: &str) -> Option<String> {
    append(existing.to_owned(), panic, || version.to_owned())
}
