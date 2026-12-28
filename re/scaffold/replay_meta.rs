//! 研究用的回放列表元数据提取器。原版列表由 GraphwarReplayControl 驱动。
//!
//! 同一回放里，早期的 GameNameInfo 可能仍写 Graphwar Game，稍后才写入关卡名。
//! 关卡名与四种模式分别保留最后读到的值。事件所用的换行分隔格式见下方样例。
//! 文件名则用于恢复时间戳。
//!
//! 这里先解压完整文件，再限制扫描量。401 份冻结回放中，最远的相关行起始于
//! 字节 62,401。64 KiB 是本工具的选择。用以下命令对照全量扫描。
//! `cargo test --offline -p gw2-re --lib replay_meta -- --nocapture`

use std::path::Path;

use crate::graphwar_replay_player::{gunzip, is_gzip};

/// 研究工具预览扫描的明文字节上限。遇到未结束的 UTF-8 字符时回退到字符起点。
pub const HEAD_CAP: usize = 64 * 1024;

/// 一份回放的列表元数据。字段全是**字符串原值**（不翻译、不美化）：
/// 它们来自回放里的枚举名（`EveryUnit` / `SequentialTurns` / …），由界面层决定用哪张图。
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ReplayMeta {
    /// 读到至少一条事件 ⇒ true；`false` 时看 [`Self::error`]。
    pub ok: bool,
    pub error: String,
    /// `GameNameInfo.game_name`（**最后一个**）。空串 = 回放里没有这条事件。
    pub game_name: String,
    /// `AxisModeInfo.axis_mode`
    pub axis_mode: String,
    /// `FunctionModeInfo.function_mode`
    pub function_mode: String,
    /// `TurnModeInfo.turn_mode`
    pub turn_mode: String,
    /// `TimeModeInfo.time_mode`
    pub time_mode: String,
    /// 解析进去的明文字节数（≤ [`HEAD_CAP`]）。
    pub scanned: usize,
    /// 整份明文有多少字节（不含被截掉的部分时仍有意义：超 [`HEAD_CAP`] 时它就是真实大小）。
    pub plain_len: usize,
    /// 输入是不是 gzip（真实回放是；明文回放不是）。
    pub gzipped: bool,
    /// 语料里出现过解析不了的行（跳过并计数，与 `tools/parse_replay.py` 同口径）。
    pub skipped_lines: usize,
}

/// 从一段**已经解压好**的明文里抽字段 —— 也是单元测试的入口。
///
/// 只认这 5 个事件，且**后面的覆盖前面的**（见模块文档"取哪一条"）。
pub fn parse_head(text: &str) -> ReplayMeta {
    parse_with_cap(text, HEAD_CAP)
}

/// 同 [`parse_head`]，但扫描上限可由调用方给（`usize::MAX` = 整份）。
/// 语料校验用：拿"整份的结果"当基准去比"头部上限的结果"。
pub fn parse_with_cap(text: &str, cap_bytes: usize) -> ReplayMeta {
    let mut m = ReplayMeta::default();
    let bytes = text.as_bytes();
    let cap = text.floor_char_boundary(cap_bytes);
    // 按行切：只在 `cap` 之内找换行，**不**切整份字符串（大回放上省一次分配）。
    let mut start = 0usize;
    while start < cap {
        let end = match text[start..cap].find('\n') {
            Some(i) => start + i,
            None => cap,
        };
        let line = text[start..end].trim();
        if !line.is_empty() {
            if !apply_line(line, &mut m) {
                m.skipped_lines += 1;
            }
        }
        m.scanned = end;
        start = end + 1;
    }
    m.plain_len = bytes.len();
    m.ok = !m.game_name.is_empty()
        || !m.axis_mode.is_empty()
        || !m.function_mode.is_empty()
        || !m.turn_mode.is_empty()
        || !m.time_mode.is_empty();
    if !m.ok && m.error.is_empty() {
        m.error = "前 64 KiB 里没有任何模式/关卡事件".to_string();
    }
    m
}

/// 只读事件名和对应的字符串字段。
fn apply_line(line: &str, m: &mut ReplayMeta) -> bool {
    // 事件名 = `"event":{` 之后的第一个 JSON 键。
    let body = match line.find("\"event\":{") {
        Some(i) => &line[i + 9..],
        None => return false,
    };
    let key = match first_quoted(body) {
        Some(k) => k,
        None => return false,
    };
    let field = match key {
        "GameNameInfo" => "game_name",
        "AxisModeInfo" => "axis_mode",
        "FunctionModeInfo" => "function_mode",
        "TurnModeInfo" => "turn_mode",
        "TimeModeInfo" => "time_mode",
        _ => return false,
    };
    let value = match string_field(body, field) {
        Some(v) => v,
        None => return true, // 事件认得、字段缺 ⇒ 不算坏行
    };
    match key {
        "GameNameInfo" => m.game_name = value.to_string(),
        "AxisModeInfo" => m.axis_mode = value.to_string(),
        "FunctionModeInfo" => m.function_mode = value.to_string(),
        "TurnModeInfo" => m.turn_mode = value.to_string(),
        "TimeModeInfo" => m.time_mode = value.to_string(),
        _ => unreachable!(),
    }
    true
}

/// `"<name>":"<value>"` 里的 `<value>`（第一个非转义引号前的内容）。
fn string_field<'a>(s: &'a str, name: &str) -> Option<&'a str> {
    let pat = format!("\"{name}\":");
    let i = s.find(&pat)?;
    let rest = s[i + pat.len()..].trim_start();
    let rest = rest.strip_prefix('"')?;
    let mut out_end = None;
    let mut esc = false;
    for (k, ch) in rest.char_indices() {
        if esc {
            esc = false;
            continue;
        }
        match ch {
            '\\' => esc = true,
            '"' => {
                out_end = Some(k);
                break;
            }
            _ => {}
        }
    }
    let e = out_end?;
    // 保留原始转义。这个预览工具不负责 JSON 字符串的解码。
    Some(&rest[..e])
}

/// 第一个 JSON 字符串键（`"xxx"` 里的 xxx）。
fn first_quoted(s: &str) -> Option<&str> {
    let rest = s.trim_start().strip_prefix('"')?;
    let e = rest.find('"')?;
    Some(&rest[..e])
}

impl ReplayMeta {
    /// 从**原始文件字节**抽取（gzip 或明文都吃，与 `tools/parse_replay.py` 同口径）。
    pub fn from_raw(raw: &[u8]) -> Self {
        let mut m = ReplayMeta::default();
        if raw.is_empty() {
            m.error = "空文件".to_string();
            return m;
        }
        let plain = if is_gzip(raw) {
            m.gzipped = true;
            match gunzip(raw) {
                Ok(p) => p,
                Err(e) => {
                    m.error = format!("gzip 解压失败：{}", e.as_str());
                    return m;
                }
            }
        } else {
            raw.to_vec()
        };
        if plain.is_empty() {
            m.error = "解压后是空的（空回放）".to_string();
            m.plain_len = 0;
            return m;
        }
        let text = String::from_utf8_lossy(&plain);
        let mut out = parse_head(&text);
        out.gzipped = m.gzipped;
        out
    }

    /// 从磁盘上的一个文件抽取（只读）。
    pub fn from_path(p: &Path) -> Self {
        match std::fs::read(p) {
            Ok(raw) => Self::from_raw(&raw),
            Err(e) => ReplayMeta { error: format!("读不到：{e}"), ..Default::default() },
        }
    }

    /// 界面用的四个模式图标名（`GwIcons` 的键）。**空串 = 回放里没有这个模式事件**，
    /// 此时返回空串，由界面层决定画不画（**不猜默认档**：猜错就是自造画面）。
    pub fn axis_icon(&self) -> &'static str {
        match self.axis_mode.as_str() {
            "NoAxis" => "axis_option_0",
            "OnlyMainAxes" | "OnlyMainAxis" => "axis_option_1",
            "EveryFiveUnits" | "EveryFive" => "axis_option_2",
            "EveryUnit" => "axis_option_3",
            _ => "",
        }
    }

    pub fn function_icon(&self) -> &'static str {
        match self.function_mode.as_str() {
            "NormalFunction" => "fx_option",
            "DiffEqFunction" => "dx_dy_option",
            _ => "",
        }
    }

    pub fn turn_icon(&self) -> &'static str {
        match self.turn_mode.as_str() {
            "SequentialTurns" => "turns_sequential",
            "SimultaneousTurns" => "turns_simultaneous",
            _ => "",
        }
    }

    pub fn time_icon(&self) -> &'static str {
        match self.time_mode.as_str() {
            "Timer30s" => "turn_30s",
            "Timer1m" => "turn_1m",
            "Timer2m" => "turn_2m",
            "Timer3m" => "turn_3m",
            "Timer5m" => "turn_5m",
            "TimerInf" => "turn_inf",
            _ => "",
        }
    }

    /// 四个图标名，顺序 = `replay_entry.tscn` 的 `AxisModeButton` / `FunctionModeButton` /
    /// `TurnModeButton` / `TimeModeButton`。
    pub fn mode_icons(&self) -> [&'static str; 4] {
        [self.axis_icon(), self.function_icon(), self.turn_icon(), self.time_icon()]
    }
}

/// 文件名 → 录制时间。**文件名就是 unix 时间戳、没有扩展名**（`docs/78` §1）。
///
/// 原版真帧证据（`docs/06-verification.md` (6-56.1)）：`1793897298` 显示 `2026-11-05 16:48:18` = 该时间戳的
/// **UTC** 时间，而文件的 `mtime` 是拷贝时间（6 月 28 日）⇒ 原版读的是**文件名**，
/// 不是 `mtime`，且按 **UTC** 格式化。
pub fn timestamp_from_name(name: &str) -> Option<i64> {
    if name.is_empty() || !name.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    name.parse::<i64>().ok()
}

/// unix 秒 → `YYYY-MM-DD HH:MM:SS`（UTC，无闰秒），形状与原版真帧逐字符相同。
///
/// 只用整数运算（`docs/35` §2：tick 时钟 60 Hz，与时区无关）；算法是
/// Howard Hinnant 的 `civil_from_days`（`days_from_civil` 的逆）。
pub fn format_utc(ts: i64) -> String {
    let days = ts.div_euclid(86_400);
    let secs = ts.rem_euclid(86_400);
    // 1970-01-01 起的天数 → (y, m, d)
    let z = days + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = z - era * 146_097; // [0, 146096]
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365; // [0, 399]
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100); // [0, 365]
    let mp = (5 * doy + 2) / 153; // [0, 11]
    let d = doy - (153 * mp + 2) / 5 + 1; // [1, 31]
    let m = if mp < 10 { mp + 3 } else { mp - 9 }; // [1, 12]
    let y = if m <= 2 { y + 1 } else { y };
    format!(
        "{:04}-{:02}-{:02} {:02}:{:02}:{:02}",
        y,
        m,
        d,
        secs / 3600,
        (secs % 3600) / 60,
        secs % 60
    )
}

// ---------------------------------------------------------------------------
// 单元测试
// ---------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;

    const SAMPLE: &str = concat!(
        r#"{"event":{"GameStateInfo":{"game_state":"Connecting"}},"tick":1}"#,
        "\n",
        r#"{"event":{"AxisModeInfo":{"axis_mode":"EveryUnit"}},"tick":2}"#,
        "\n",
        r#"{"event":{"FunctionModeInfo":{"function_mode":"NormalFunction"}},"tick":2}"#,
        "\n",
        r#"{"event":{"TimeModeInfo":{"time_mode":"Timer1m"}},"tick":2}"#,
        "\n",
        r#"{"event":{"GameNameInfo":{"game_name":"Graphwar Game"}},"tick":2}"#,
        "\n",
        r#"{"event":{"TurnModeInfo":{"turn_mode":"SequentialTurns"}},"tick":2}"#,
        "\n",
        r#"{"event":{"GameNameInfo":{"game_name":"Level 0"}},"tick":6}"#,
        "\n",
        r#"{"event":{"TimeModeInfo":{"time_mode":"TimerInf"}},"tick":6}"#,
        "\n",
    );

    /// 最后一个值胜出：tick 2 的 `Graphwar Game` / `Timer1m` 必须被 tick 6 的覆盖。
    #[test]
    fn last_value_wins_and_matches_original_frame() {
        let m = parse_head(SAMPLE);
        assert!(m.ok);
        assert_eq!(m.game_name, "Level 0");
        assert_eq!(m.time_mode, "TimerInf");
        assert_eq!(m.axis_mode, "EveryUnit");
        assert_eq!(m.function_mode, "NormalFunction");
        assert_eq!(m.turn_mode, "SequentialTurns");
        assert_eq!(m.mode_icons(), ["axis_option_3", "fx_option", "turns_sequential", "turn_inf"]);
    }

    /// 第 2 份冻结回放的函数模式是 `DiffEqFunction` ⇒ `dx_dy_option`（原版真帧第 2 行）。
    #[test]
    fn diff_eq_function_picks_dx_dy_icon() {
        let text = SAMPLE.replace("NormalFunction", "DiffEqFunction");
        assert_eq!(parse_head(&text).function_icon(), "dx_dy_option");
    }

    /// 坏行跳过并计数；完全不认识的 JSONL 不炸、也不是 ok。
    #[test]
    fn bad_lines_are_skipped_not_fatal() {
        let text = "\nnot json\n{\"event\":{\"PosInfo\":{\"entity_id\":230}}}\n{\"event\":\n";
        let m = parse_head(text);
        assert!(!m.ok);
        assert_eq!(m.skipped_lines, 3);
        assert!(!m.error.is_empty());
    }

    /// 解析上限是 64 KiB：超出的行不读（`plain_len` 仍是真实长度）。
    #[test]
    fn head_cap_stops_scanning() {
        let pad = "{\"event\":{\"PosInfo\":{\"entity_id\":1}}}\n".repeat(4000);
        assert!(pad.len() > HEAD_CAP);
        let text = format!("{pad}{}", r#"{"event":{"GameNameInfo":{"game_name":"Level 9"}},"tick":9}"#);
        let m = parse_head(&text);
        assert_eq!(m.scanned, HEAD_CAP);
        assert_eq!(m.plain_len, text.len());
        assert_eq!(m.game_name, "", "上限之后的事件不该被读到");
    }

    #[test]
    fn preview_cap_inside_a_multibyte_character() {
        let first = "{\"event\":{\"GameNameInfo\":{\"game_name\":\"Level 0\"}},\"tick\":6}\n";
        let text = format!("{first}界");
        for n in 0..3 {
            let parsed = parse_with_cap(&text, first.len() + n);
            assert_eq!(parsed.game_name, "Level 0");
            assert!(parsed.scanned <= first.len());
        }
    }

    #[test]
    fn plaintext_and_empty_inputs() {
        let m = ReplayMeta::from_raw(SAMPLE.as_bytes());
        assert!(!m.gzipped);
        assert_eq!(m.game_name, "Level 0");
        let e = ReplayMeta::from_raw(b"");
        assert!(!e.ok);
        assert_eq!(e.error, "空文件");
    }

    /// 时间戳：文件名 → UTC 字符串（原版真帧两个样本逐字符对上）。
    #[test]
    fn timestamp_from_name_formats_utc_like_the_original_frame() {
        assert_eq!(timestamp_from_name("1793897298"), Some(1_793_897_298));
        assert_eq!(format_utc(1_793_897_298), "2026-11-05 16:48:18");
        assert_eq!(format_utc(1_783_255_495), "2026-07-05 12:44:55");
        // 带扩展名/非数字 ⇒ 不认（真实回放名是纯数字）
        assert_eq!(timestamp_from_name("1793897298.replay"), None);
        assert_eq!(timestamp_from_name(""), None);
        // 闰年 2 月 29 日与纪元点
        assert_eq!(format_utc(0), "1970-01-01 00:00:00");
        assert_eq!(format_utc(951_782_400), "2000-02-29 00:00:00");
        assert_eq!(format_utc(-1), "1969-12-31 23:59:59");
    }
}
