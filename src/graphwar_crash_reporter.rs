//! 原版 `src/graphwar_crash_reporter.rs` —— **崩溃日志的上报端**（2026 版才有的模块）。
//!
//! ## 为什么 2024 版里找不到它（`观测`）
//!
//! 2024-07-30 首发周那一版（本仓库旧文档里的 `6eee7bb8…`）**0 个符号、0 个字符串**；
//! 2026 版有 **8 处** `src/graphwar_crash_reporter.rs:NN` 字面量，
//! 而其它模块各只有 1 处 —— 这是**唯一**一个"两份二进制字符串计数不同"的游戏模块，
//! 所以它确实是**后来加的功能**，不是我们上一轮漏扫。
//!
//! ## 三个函数（arm64 2.0.60 符号，`观测`）
//!
//! | 符号 | arm64 | 字节 | 干什么 |
//! |---|---|---|---|
//! | `GraphwarCrashReporter::send_pending_report` | `0x4ca444` | 1136 | 起一个**线程**把待发崩溃报告送出去 |
//! | `GraphwarCrashReporter::resolve_default_address` | `0x4ca8b4` | 980 | 决定"发到哪" |
//! | `GraphwarCrashReporter::clear_report` | `0x4ca340` | 260 | 把崩溃日志清空 |
//!
//! 〔观测〕三个方法的参数里均没有实例接收者。原版类型是否有字段仍未知。
//!
//! ## 发到哪（`逐位` + `观测`）
//!
//! `resolve_default_address` 里出现 **`mov w8,#0xa7dc`（= 42972）两次** ⇒
//! **`CRASH_REPORT_PORT = 42972`**，与 CLI 帮助文本里的
//! `e.g. 127.0.0.1:42972` 完全对得上（`.rodata` 里的 clap 帮助串）。
//!
//! 〔观测〕Linux 0x43822f..0x43838a 先看启动时解析好的可选 SocketAddr。
//! 显式地址直接使用。缺失时 0x4c6520 请求目录，去首尾空白后解析完整 SocketAddr，
//! 只保留 IP，并将端口设为 42972。无地址就保留待发日志。样本见
//! `fixtures/crash_report_truth.jsonl`。命令行解析另见 `graphwar_root_node::Args`。
//! CLI 的大写占位符没有在这两条路径触发同名环境变量读取。
//!
//! ## 什么时候装钩子（`观测`，arm64 `bl` 图）
//!
//! **`GraphwarRootNode::ready`** 里连着调两个（`ready` 是 7932 字节的启动函数）：
//!
//! ```text
//! <GraphwarRootNode as INode>::ready +0x30  →  backtracer::Backtracer::install_panic_log_hook
//! <GraphwarRootNode as INode>::ready +0x44  →  graphwar_crash_reporter::GraphwarCrashReporter::send_pending_report
//! ```
//!
//! 顺序很重要：**先装钩子，再补发上一次的**。⇒ 游戏**每次进主场景**都会装一次，
//! 而不是 `main()` 里一次性的（`ready` 会被 Godot 反复回调）。
//!
//! ## 一条日志的生命周期
//!
//! ```text
//! 进程 panic
//!   └─ backtracer 仅在文件为空或读取失败时写入版本和 OS 行。
//!       随后追加 UTC 时间、线程名和 PanicHookInfo，见 crate::backtracer。
//! 下次进主场景
//!   └─ 原版 ready → send_pending_report（复原端仅在显式提供宿主时运行）
//!        ├─ 日志为空 / 不存在 → 直接返回
//!        └─ spawn 线程
//!             ├─ 无显式地址时查目录，失败保留日志
//!             ├─ 连不上或发送失败时打印错误，保留日志
//!             └─ 发送成功后清空日志，失败时打印路径与错误
//! ```

/// 崩溃日志落盘位置。`逐位`：`.rodata` 字面量 `user://crash_log.txt`；
/// arm64 `0x1c2b89` 被 **3** 条指令引用，分别落在 `backtracer` 的 hook 与
/// `clear_report` 里（x86 目标：`0x4b8bd0` ×1、`0x4c5fa0` ×2）。
pub const CRASH_LOG_PATH: &str = "user://crash_log.txt";

/// 上报端口。`逐位`：`resolve_default_address` 里 `mov w8,#0xa7dc`（42972）。
pub const CRASH_REPORT_PORT: u16 = 42972;

/// 全局服务器地址的来源（`BROKER_ADDRESS` 与崩溃上报共用）。`逐位`：`.rodata` 39 字节字面量。
pub const GLOBAL_SERVER_URL: &str = "https://graphwar.com/graphwar_II_ip.txt";

/// clap 参数名（`逐位`：`.rodata` 的 clap 定义块，`0x1bdaaf` 起）。
pub const CLI_ARG_SNAKE: &str = "crash_report_address";
/// 帮助页中的值占位符。
pub const CLI_VALUE_NAME: &str = "CRASH_REPORT_ADDRESS";
/// 命令行风格写法（同块）。
pub const CLI_ARG_KEBAB: &str = "crash-report-address";

/// 时间戳格式串 `%Y-%m-%d %H:%M:%S`（`逐位`：`.rodata` 字面量在 arm64 `0x1a177c`，17 字节）。
///
/// ⚠️ **T106 更正（2026-11-28）**：旧注释写"被本模块与 `backtracer` 共用"—— **不成立**。
/// 全 `.text` 里指向 `0x1a177c` 的 `adrp+add` 只有 **1 处**（`0x4cb478`/`0x4cb47c`），
/// 所属函数是 `graphwar_replay_control::GraphwarReplayScreenControl::process`
/// （`0x4cb138`，回放播放时钟那一段），**不是**本模块、也不是 `backtracer`。
/// 本模块与 `backtracer` 的时间戳都是 **`chrono::Utc::now()` 的默认 Display**
/// （`clear_report` `0x4ca36c bl Utc::now` + `0x4ca3b8 DateTime<Tz> as Display::fmt`；
///  hook 闭包 `0x4bf0b4 bl Utc::now` + `0x4bf0bc` 同一 fmt）。
/// 复跑：`llvm-objdump -d --no-show-raw-insn <.so> | grep -B1 '#0x77c'`（只该有一处 `adrp …0x1a1000`）。
/// ⇒ 这个常量留在本模块只因为它确实是同一份构建里的字面量，**不被本模块任何函数引用**。
pub const TIMESTAMP_FORMAT: &str = "%Y-%m-%d %H:%M:%S";

/// `clear_report` 的动作：**把日志truncate 成空**。`逐位`：
/// arm64 `0x4ca35c` `bl std::fs::write::inner`，随后紧跟
/// `chrono::offset::utc::Utc::now` + `format_inner` ⇒ 写失败才拼错误串。
pub const CLEAR_WRITES_EMPTY: bool = true;

/// `.rodata` 里这几条消息的**原文**，逐条可 grep 求证。
pub const MESSAGES: [&str; 5] = [
    "Crash report pending but no crash report server address is available.",
    "Failed to connect to crash report server at ",
    "Failed to send crash report to ",
    "Crash report sent to ",
    "Failed to clear crash log at ",
];

/// 第一条来自根节点的命令行解析，第二条来自默认地址解析。
pub const PARSE_MESSAGES: [&str; 2] = [
    "Failed to parse --crash_report_address: ",
    "Failed to parse global server address for crash reporting: ",
];

// ===========================================================================
// T106 落码：`clear_report`（arm64 `0x4ca340` / 260 B，527 分母外）
// ===========================================================================

/// `clear_report` 的动作：`std::fs::write(path, &[])` —— 把日志 **truncate 成空**。
///
/// 逐指令（Android 2.0.60 arm64 `0x4ca340..0x4ca444`）：
///
/// ```text
/// 0x4ca350  mov  w2,#0x1 / 0x4ca354 mov x3,xzr    ; contents = &[]（**指针 1 = 悬垂、长度 0**）
/// 0x4ca358  stp  x0,x1,[sp]                       ; (x0,x1) = path 的 (ptr,len) —— **没有 &self**
/// 0x4ca35c  bl   std::fs::write::inner            ; fs::write::<&Path, &[u8]>(path, &[])
/// 0x4ca360  cbz  x0,0x4ca400                      ; Ok ⇒ **静默返回**（连日志都不打）
///   ── 失败才走下面 ──
/// 0x4ca36c  bl   chrono::offset::utc::Utc::now    ; 时间戳（**默认 Display**，不是 TIMESTAMP_FORMAT）
/// 0x4ca3a0  bl   alloc::fmt::format_inner         ; format! 串在 0x1805a0（见 CLEAR_FAILED_PIECES）
/// 0x4ca3e0  bl   std::io::stdio::_print           ; 串在 0x18769c（见 CLEAR_LOG_PIECES）⇒ **stdout**
/// 0x4ca3f8  bl   drop_in_place<std::io::Error>
/// 0x4ca400  ldp/ret
/// ```
///
/// 两个不显然的点：
/// 1. **`contents` 是空切片**：`x2 = 1`（`NonNull::dangling()` 形式的合法空切片指针）、`x3 = 0`（长度）
///    ⇒ 不是"写一行提示"，是**清空文件**；
/// 2. Linux 0x4c5e9b 使用路径作为失败正文的第一项，时间戳只在日志前缀出现。
///
/// ⚠️ 档位：**观测**（逐指令 + `.rodata` 逐字解出的两段格式串）。
/// `GraphwarCrashReporter` 是**无 `self` 的关联函数/自由函数集合**（`x0/x1` 直接就是 path 的
/// (ptr,len)，没有 self 寄存器）⇒ 原版类型大概率是 ZST（`推断`：没读 `new`，因为它没有）。
pub struct GraphwarCrashReporter;

/// `clear_report` **失败消息**的格式片段（`.rodata` 紧凑格式串 `0x1805a0` 逐字解出）。
///
/// 编码方式（本轮实测）：`[len][piece]` 交错 `0xC0<下一段长度>` 的占位符`，`0x00` 收尾：
/// `\x1d` + `"Failed to clear crash log at "` + `\xC0\x02` + `": "` + `\xC0\x01` + `"."` + `\x00`
/// ⇒ 2 个占位符、3 段文本、**结尾一个句点**。
pub const CLEAR_FAILED_PIECES: [&str; 3] = ["Failed to clear crash log at ", ": ", "."];

/// `clear_report` **打印行**的格式片段（`.rodata` `0x18769c` 逐字解出）：
/// `\x01` + `"["` + `\xC0\x27` + `"] src/graphwar_crash_reporter.rs:100 - "` + `\xC0\x01` + `"\n"`
/// ⇒ 2 个占位符，第二段里那条硬编码的 **`src/graphwar_crash_reporter.rs:100`**
/// 是原版这行 `log!`/`println!` 的**源码行号**（⇒ 该打印语句在原版文件第 100 行）。
pub const CLEAR_LOG_PIECES: [&str; 3] = ["[", "] src/graphwar_crash_reporter.rs:100 - ", "\n"];

/// 两类取址失败的正文相同，原版打印点分别在 :92 和 :87。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DirectoryError {
    Get,
    Text,
}

/// 外部 I/O 边界。测试只用合成数据，客户端不自动安装日志上报或对外传输。
/// 时间戳和真实文件写入留在默认实现，以便单独核验本机文件行为。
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

pub trait ReportWorker: ReportOutput {
    type Connection: std::io::Write;

    fn directory_text(&mut self, url: &str) -> Result<String, DirectoryError>;
    fn connect_timeout(
        &mut self,
        address: std::net::SocketAddr,
        timeout: std::time::Duration,
    ) -> std::io::Result<Self::Connection>;
}

pub trait ReportHost {
    type File;
    type Worker: ReportWorker;

    fn open(&mut self, path: &str, mode: i64) -> Option<Self::File>;
    fn read_as_text(&mut self, file: &mut Self::File) -> String;
    fn close(&mut self, file: &mut Self::File);
    fn globalize_path(&mut self, path: &str) -> String;
    fn spawn(&mut self, job: impl FnOnce(&mut Self::Worker) + Send + 'static);
}

impl GraphwarCrashReporter {
    /// Linux 0x4c6520，Android 0x4ca8b4。只在没有显式目的地址时进入。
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
        // 0x4c6759 / 0x4c6764。报错使用未经 trim 的完整响应。
        match body.trim().parse::<SocketAddr>() {
            // 0x4c6825..0x4c6880 重建地址，IPv6 的 flowinfo 和 scope_id 归零。
            Ok(addr) => Some(SocketAddr::new(addr.ip(), CRASH_REPORT_PORT)),
            Err(_) => {
                worker.log(82, &format!("{}{body}.", PARSE_MESSAGES[1]));
                None
            }
        }
    }

    /// Linux 0x4c5e60，Android 0x4ca340。失败正文第一个占位符来自路径。
    pub fn clear_report(path: &str, output: &mut impl ReportOutput) {
        if let Err(error) = output.write_file(path, &[]) {
            output.outcome(SenderOutcome::ClearFailed, path, &format!("{error:?}"));
        }
    }

    /// Linux 0x4c5fa0，Android 0x4ca444。主线程在判空前关闭文件。
    /// Linux 0x4c6199..0x4c61ef 捕获完整原文、绝对路径和显式地址。
    pub fn send_pending_report(host: &mut impl ReportHost, address: Option<std::net::SocketAddr>) {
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
        // Linux 0x438220，Android 0x48e964。只有 write_all 成功才清空文件。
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

/// 0x4c5e9b 将入参 &str 交给第一个占位符，第二个用 io::Error 的 Debug。
pub fn clear_report_error_message(path: &str, error: &str) -> String {
    let p = CLEAR_FAILED_PIECES;
    format!("{}{}{}{}{}", p[0], path, p[1], error, p[2])
}

/// `"[{timestamp}] src/graphwar_crash_reporter.rs:100 - {message}\n"`（片段见 [`CLEAR_LOG_PIECES`]）。
pub fn clear_report_log_line(timestamp: &str, message: &str) -> String {
    let p = CLEAR_LOG_PIECES;
    format!("{}{}{}{}{}", p[0], timestamp, p[1], message, p[2])
}

// ===========================================================================
// T106 落码：`send_pending_report`（arm64 `0x4ca444` / 1136 B，527 分母外）
// ===========================================================================

/// Godot `FileAccess::open(path, flags)` 的 `flags` 实参：**只读**。
///
/// 真值：`0x4ca474 mov w2,#0x1` 紧接 `0x4ca478 bl FileAccess::open`（真名见 `.symtab`：
/// `godot_core::gen::classes::file_access::re_export::FileAccess::open`）。
pub const FILE_ACCESS_READ: i64 = 1;

/// 发送线程四条日志对应的输出点。无地址时还有一条 :54 提示。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SenderOutcome {
    /// `Crash report sent to {addr}.` —— 打印模板行号 **62**（`.rodata` `0x18d642`）。
    Sent,
    /// `Failed to send crash report to {addr}: {err}.` —— 行号 **65**（`0x18b1d6` 消息 / `0x17ecd7` 打印）。
    SendFailed,
    /// `Failed to connect to crash report server at {addr}: {err}.` —— 行号 **68**（`0x18cc53` / `0x17df1f`）。
    ConnectFailed,
    /// `Failed to clear crash log at {path}: {err}.` —— 行号 **100**（`0x1805a0` / `0x18769c`；
    /// 发送线程内调用的 [`GraphwarCrashReporter::clear_report`] 的打印点）。
    ClearFailed,
}

impl SenderOutcome {
    /// 原版这次 `log!` 调用所在的源码行号（`.rodata` 打印模板里硬编码，逐字）。
    pub const fn source_line(self) -> u32 {
        match self {
            SenderOutcome::Sent => 62,
            SenderOutcome::SendFailed => 65,
            SenderOutcome::ConnectFailed => 68,
            SenderOutcome::ClearFailed => 100,
        }
    }
}

/// 发送线程里那四条消息的**正文**（`.rodata` 紧凑格式串逐字解出；`{}` 已换成实参说明）。
pub fn sender_message(outcome: SenderOutcome, addr: &str, detail: &str) -> String {
    match outcome {
        // 0x1845fe：["Crash report sent to ", "."]（1 个占位符）
        SenderOutcome::Sent => format!("Crash report sent to {addr}."),
        // 0x18b1d6：["Failed to send crash report to ", ": ", "."]
        SenderOutcome::SendFailed => format!("Failed to send crash report to {addr}: {detail}."),
        // 0x18cc53：["Failed to connect to crash report server at ", ": ", "."]
        SenderOutcome::ConnectFailed => {
            format!("Failed to connect to crash report server at {addr}: {detail}.")
        }
        // 0x1805a0：["Failed to clear crash log at ", ": ", "."]
        SenderOutcome::ClearFailed => clear_report_error_message(addr, detail),
    }
}

/// 这四个 `log!` 的打印行：`"[{ts}] src/graphwar_crash_reporter.rs:{line} - {message}\n"`。
///
/// 前三段/占位符个数全来自 `.rodata`（`0x18d642` / `0x17ecd7` / `0x17df1f` / `0x18769c`
/// 四段模板形状完全一致，只有行号不同）⇒ 原版有一个 `log!` 宏，把"调用点行号"编进格式串。
pub fn sender_log_line(timestamp: &str, outcome: SenderOutcome, message: &str) -> String {
    format!(
        "[{}] src/graphwar_crash_reporter.rs:{} - {}\n",
        timestamp,
        outcome.source_line(),
        message
    )
}

#[cfg(test)]
mod clear_report_tests {
    //! 期望值来源：arm64 `0x4ca340..0x4ca444` 的指令 + `.rodata` 两段格式串**逐字**解出
    //! （`0x1805a0` / `0x18769c`），不来自我方实现的输出（AGENTS.md §0.5）。
    use super::*;

    /// 两段格式片段是**逐字**从 `.rodata` 读出来的：段数、占位符个数、结尾标点都要对上。
    #[test]
    fn pieces_match_the_rodata_templates() {
        // 0x1805a0：\x1d"Failed to clear crash log at "\xC0\x02": "\xC0\x01"."\x00
        assert_eq!(CLEAR_FAILED_PIECES[0], "Failed to clear crash log at ");
        assert_eq!(
            CLEAR_FAILED_PIECES[0].len(),
            0x1d,
            "紧凑串第一字节就是 0x1d = 29"
        );
        assert_eq!(CLEAR_FAILED_PIECES[1], ": ");
        assert_eq!(CLEAR_FAILED_PIECES[1].len(), 0x02, "\\xC0\\x02 里的 0x02");
        assert_eq!(
            CLEAR_FAILED_PIECES[2], ".",
            "结尾句点（\\xC0\\x01 后的 1 字节段）"
        );
        assert_eq!(CLEAR_FAILED_PIECES[2].len(), 0x01);

        // 0x18769c：\x01"["\xC0\x27"] src/graphwar_crash_reporter.rs:100 - "\xC0\x01"\n"
        assert_eq!(CLEAR_LOG_PIECES[0], "[");
        assert_eq!(CLEAR_LOG_PIECES[0].len(), 0x01);
        assert_eq!(
            CLEAR_LOG_PIECES[1],
            "] src/graphwar_crash_reporter.rs:100 - "
        );
        assert_eq!(CLEAR_LOG_PIECES[1].len(), 0x27, "紧凑串里的 0x27 = 39");
        assert_eq!(CLEAR_LOG_PIECES[2], "\n");
        assert_eq!(CLEAR_LOG_PIECES[2].len(), 0x01);
    }

    #[derive(Default)]
    struct Disk {
        messages: Vec<(u32, String)>,
    }

    impl ReportOutput for Disk {
        fn log(&mut self, line: u32, message: &str) {
            self.messages.push((line, message.into()));
        }
    }

    #[test]
    fn failure_line_has_path_and_one_timestamp() {
        let ts = "2026-11-28 22:15:48 UTC";
        let msg = clear_report_error_message("/example/日志.txt", "error");
        let line = clear_report_log_line(ts, &msg);
        assert_eq!(line, format!(
            "[{ts}] src/graphwar_crash_reporter.rs:100 - Failed to clear crash log at /example/日志.txt: error.\n"
        ));
    }

    /// 真行为：**已存在的文件被清空**（0x4ca354 `x3 = 0` ⇒ 长度 0 的空切片），不是"写一行提示"。
    #[test]
    fn clear_report_truncates_an_existing_file() {
        let mut path = std::env::temp_dir();
        path.push(format!("gw2_t106_clear_report_{}.txt", std::process::id()));
        std::fs::write(&path, b"2026-11-28 00:00:00 boom\nsecond line\n").unwrap();
        assert!(std::fs::metadata(&path).unwrap().len() > 0);

        let mut disk = Disk::default();
        GraphwarCrashReporter::clear_report(path.to_str().unwrap(), &mut disk);
        assert!(disk.messages.is_empty());
        assert_eq!(
            std::fs::read(&path).unwrap(),
            Vec::<u8>::new(),
            "文件必须变空"
        );
        let _ = std::fs::remove_file(&path);
    }

    #[test]
    fn clear_report_reports_the_io_error_on_failure() {
        let path = std::env::temp_dir().join(format!("gw2_t106_absent_{}/log", std::process::id()));
        assert!(!path.parent().unwrap().exists());
        let mut disk = Disk::default();
        let filename = path.to_str().unwrap();
        GraphwarCrashReporter::clear_report(filename, &mut disk);
        assert_eq!(disk.messages.len(), 1);
        assert_eq!(disk.messages[0].0, 100);
        assert!(disk.messages[0]
            .1
            .starts_with(&format!("Failed to clear crash log at {filename}: ")));
        assert!(disk.messages[0].1.ends_with("."));
    }
}

#[cfg(test)]
mod send_pending_report_tests {
    //! 期望值来源：arm64 `0x4ca444..0x4ca6d8`（主线程）+ `0x48e964..0x48ed80`（发送线程）的指令，
    //! 以及 `.rodata` 四段紧凑格式串**逐字**解出（`0x1a1485` 路径 / 四段模板）。
    use super::*;

    /// `user://crash_log.txt` 既是 open 的实参也是 globalize_path 的实参（同一段 20 字节字面量，0x1a1485）。
    #[test]
    fn pending_report_reads_and_globalizes_the_same_path() {
        assert_eq!(CRASH_LOG_PATH, "user://crash_log.txt");
        assert_eq!(
            CRASH_LOG_PATH.len(),
            0x14,
            "0x4ca470 mov w1,#0x14 / 0x4ca568 mov w2,#0x14"
        );
        assert_eq!(FILE_ACCESS_READ, 1, "0x4ca474 mov w2,#0x1");
    }

    /// 四条消息与四个源码行号（`.rodata` 逐字）：62 成功 / 65 发失败 / 68 连失败 / 100 清失败。
    #[test]
    fn sender_messages_and_source_lines_match_rodata() {
        assert_eq!(SenderOutcome::Sent.source_line(), 62);
        assert_eq!(SenderOutcome::SendFailed.source_line(), 65);
        assert_eq!(SenderOutcome::ConnectFailed.source_line(), 68);
        assert_eq!(SenderOutcome::ClearFailed.source_line(), 100);

        assert_eq!(
            sender_message(SenderOutcome::Sent, "[::1]:42972", ""),
            "Crash report sent to [::1]:42972."
        );
        assert_eq!(
            sender_message(SenderOutcome::SendFailed, "[::1]:42972", "broken pipe"),
            "Failed to send crash report to [::1]:42972: broken pipe."
        );
        assert_eq!(
            sender_message(
                SenderOutcome::ConnectFailed,
                "[::1]:42972",
                "Connection refused"
            ),
            "Failed to connect to crash report server at [::1]:42972: Connection refused."
        );
        assert_eq!(
            sender_message(SenderOutcome::ClearFailed, "/log", "Permission denied"),
            "Failed to clear crash log at /log: Permission denied."
        );

        let line = sender_log_line("TS", SenderOutcome::SendFailed, "X");
        assert_eq!(line, "[TS] src/graphwar_crash_reporter.rs:65 - X\n");
        // 与 clear_report 自己的打印点（:100）不是同一行 ⇒ 两处独立
        assert_eq!(
            super::clear_report_log_line("TS", "M"),
            sender_log_line("TS", SenderOutcome::ClearFailed, "M")
        );
    }
}
