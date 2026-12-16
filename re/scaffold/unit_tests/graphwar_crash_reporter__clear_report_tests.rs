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
