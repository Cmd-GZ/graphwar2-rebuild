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
