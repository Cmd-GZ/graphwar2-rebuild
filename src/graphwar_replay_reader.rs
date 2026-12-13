//! 回放读取器从 `user://replays/` 更新文件名列表，把单个文件解成 Vec<EventInfo>。
//! 播放器另行处理时钟和派发。这里保留原文件顺序。
//!
//! | 原版函数 | Android arm64 | Linux x86-64 | 观测 |
//! |---|---|---|---|
//! | load_games | `0x3da190` | `0x3d76f0` | `0x3d7813` 复制 8 字节 GString，`0x3bf8a0` 转成 24 字节 String，`0x3d78ce` 覆盖旧 Vec |
//! | load_game | `0x3da370` | `0x3d7950` | `0x3d7a3d` 用 READ 打开，`0x3d7a89` 给出 10,000,000 字节上限 |
//!
//! 〔观测〕Linux `0x3d79af` 和 `0x3d79bd` 直接物化重叠的两个八字节立即数，
//! 合出 15 字节目录名。查目录字符串引用会漏掉该处。`0x3d5740` 是写入函数。
//! `0x3d79ea` 从第三个寄存器参数取文件名指针和长度，`0x3d83ae` 读取容量并释放。
//! 〔推断〕传入名称为按值 String，列表存于 reader 自身。
//!
//! 〔逐位〕tools/replay_reader_oracle.py 运行两条入口和原版写入函数。
//! 整体解压或 UTF-8 转换失败得到空表。成功后逐行走 EventInfo 的 serde
//! visitor，局部错误只丢该行。首个 gzip 成员之后的字节不进入事件列表。

use std::io::Read;

use flate2::read::GzDecoder;
use crate::_scaffold::replay_inflate::{is_gzip, InflateError};
use crate::graphwar_game_recorder::EventInfo;

/// 档位：**逐位**（arm64 `.rodata 0x19bdef` + `mov w1,#0xf`；x86 `0x1bf7d7` + `mov $0xf`）。
pub const REPLAY_DIR: &str = "user://replays/";

/// [`REPLAY_DIR`] 的字节数（指令里的立即数 `0xf`）。档位：**观测**（`0x3da1bc`）。
pub const REPLAY_DIR_LEN: usize = 15;

/// `FileAccess::open` 的模式实参。Godot 的 `Mode::READ` = **1**。
///
/// 档位：**观测**（arm64 `0x3da400 mov w1,#1`）；"1 就是 READ"是 Godot 枚举口径（**推断**）。
pub const FILE_MODE_READ: i32 = 1;

/// 读一个回放的失败原因。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ReplayReadError {
    /// 文件不存在 / 读不动。
    Io,
    /// gzip 解压失败。
    Inflate(InflateError),
    /// 解压出来不是 UTF-8。
    NotUtf8,
    /// 一行都没解析出来。
    Empty,
}

impl ReplayReadError {
    /// 稳定的短名（测试与日志用）。
    pub fn as_str(self) -> &'static str {
        match self {
            ReplayReadError::Io => "io",
            ReplayReadError::Inflate(_) => "inflate",
            ReplayReadError::NotUtf8 => "not-utf8",
            ReplayReadError::Empty => "empty",
        }
    }
}

/// 回放文件名 → Godot 路径。`REPLAY_DIR` 自带斜杠，所以**不插**分隔符。
///
/// 与 `graphwar_game_recorder::replay_path` 的 `user://replays/<unix 秒>` 同一个口径；
/// 区别是这个函数接受**任意**名字（回放界面拿到的是目录里已有的名字）。
pub fn replay_file(name: &str) -> String {
    let mut s = String::with_capacity(REPLAY_DIR_LEN + name.len());
    s.push_str(REPLAY_DIR);
    s.push_str(name);
    s
}

/// Linux 0x3d78ce..0x3d78dc replaces the previous 24-byte Vec.
#[derive(Default, Debug)]
pub struct GraphwarReplayReader {
    pub games: Vec<String>,
}

impl GraphwarReplayReader {
    pub fn load_games<I, S>(&mut self, files: I)
    where
        I: IntoIterator<Item = S>,
        S: Into<String>,
    {
        self.games = files.into_iter().map(Into::into).collect();
    }

    /// 0x3d7950. The host supplies FileAccess::open and get_buffer.
    pub fn load_game<B: AsRef<[u8]>>(
        &self,
        name: String,
        read: impl FnOnce(&str, u32) -> Option<B>,
    ) -> Vec<EventInfo> {
        let Some(data) = read(&replay_file(&name), FILE_READ_CAP) else {
            return Vec::new();
        };
        decode_gzip(data.as_ref()).unwrap_or_default()
    }
}

pub fn load_games<I, S>(files: I) -> Vec<String>
where
    I: IntoIterator<Item = S>,
    S: Into<String>,
{
    let mut reader = GraphwarReplayReader::default();
    reader.load_games(files);
    reader.games
}

pub const FILE_ACCESS_CLASS: &str = "FileAccess";
pub const FILE_READ_CAP: u32 = 10_000_000;
pub const GZ_READ_BUFFER: usize = 0x8000;
pub const LINE_SEP: &str = "\n";
pub const EVENT_INFO_SIZE: usize = 0x50;

/// Standalone adapter for a captured file.
pub fn load_game(name: &str, bytes: &[u8]) -> Vec<EventInfo> {
    GraphwarReplayReader::default().load_game(name.to_owned(), |_, _| Some(bytes))
}

fn decode_gzip(bytes: &[u8]) -> Result<Vec<EventInfo>, ReplayReadError> {
    let input = &bytes[..bytes.len().min(FILE_READ_CAP as usize)];
    let mut text = String::new();
    GzDecoder::new(input)
        .read_to_string(&mut text)
        .map_err(|e| match e.kind() {
            std::io::ErrorKind::UnexpectedEof => ReplayReadError::Inflate(InflateError::Truncated),
            std::io::ErrorKind::InvalidData => ReplayReadError::NotUtf8,
            _ => ReplayReadError::Inflate(InflateError::BadFormat),
        })?;
    Ok(parse_event_lines(&text))
}

/// Analysis and debug entry points also accept plain JSONL. The room
/// browser calls load_game, which always requires a gzip member.
pub fn load_game_bytes(name: &str, bytes: &[u8]) -> Result<Vec<EventInfo>, ReplayReadError> {
    load_game_at(&replay_file(name), bytes)
}

pub fn load_game_at(_path: &str, bytes: &[u8]) -> Result<Vec<EventInfo>, ReplayReadError> {
    let events = if is_gzip(bytes) {
        decode_gzip(bytes)?
    } else {
        parse_event_lines(std::str::from_utf8(bytes).map_err(|_| ReplayReadError::NotUtf8)?)
    };
    if events.is_empty() {
        return Err(ReplayReadError::Empty);
    }
    Ok(events)
}

pub fn parse_event_lines(text: &str) -> Vec<EventInfo> {
    let mut out = Vec::new();
    for line in text.split(LINE_SEP) {
        if let Some(info) = parse_event_line(line) {
            out.push(info);
        }
    }
    out
}

pub fn parse_event_line(line: &str) -> Option<EventInfo> {
    serde_json::from_str(line).ok()
}

/// Highest tick, which can differ from the last tick in file order.
pub fn last_tick(events: &[EventInfo]) -> Option<u32> {
    events.iter().map(|e| e.tick).max()
}

pub fn event_names(events: &[EventInfo]) -> Vec<&'static str> {
    use crate::_scaffold::protocol::WIRE_SPEC;
    use crate::graphwar_remote_event_handler::graphwar_event_to_event;
    events
        .iter()
        .map(|e| {
            let tag = graphwar_event_to_event(&e.event).wire_tag();
            WIRE_SPEC
                .iter()
                .find(|w| w.tag == Some(tag))
                .expect("wire name")
                .name
        })
        .collect()
}
