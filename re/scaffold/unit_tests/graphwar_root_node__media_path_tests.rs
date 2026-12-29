    use super::*;
    use crate::_scaffold::re_meta::graphwar_root_node::{media_path, permissions_result};

    /// 一个只会照抄给定输入、并记录调用序的宿主。
    struct FakeHost {
        log: Vec<String>,
        dirs: Vec<(i32, bool)>,
        stamp: String,
        os: String,
        globalized: Vec<String>,
        dir_text: String,
    }

    impl MediaPathHost for &mut FakeHost {
        type Directory = String;
        fn media_log(&mut self, line: u32, message: std::fmt::Arguments<'_>) {
            self.log.push(format!("[{}] src/graphwar_root_node.rs:{line} - {message}", self.stamp));
        }
        fn system_dir(&mut self, dir: i32, shared_storage: bool) -> String {
            self.dirs.push((dir, shared_storage));
            self.dir_text.clone()
        }
        fn os_name(&mut self) -> String {
            self.os.clone()
        }
        fn globalize_media_dir(&mut self, path: &str) -> String {
            self.globalized.push(path.to_string());
            format!("/abs/{path}")
        }
    }

    fn host(os: &str) -> FakeHost {
        FakeHost {
            log: Vec::new(),
            dirs: Vec::new(),
            stamp: "S".to_string(),
            os: os.to_string(),
            globalized: Vec::new(),
            dir_text: "DIR".to_string(),
        }
    }

    /// `0x3b0119 mov esi,6` / `0x3b011e xor edx,edx`。
    #[test]
    fn system_dir_is_six_and_not_shared() {
        assert_eq!(media_path::SYSTEM_DIR, 6);
        assert!(!media_path::SHARED_STORAGE);
        let mut h = host("Android");
        let _ = GraphwarRootNode::get_media_storage_path(&mut h);
        assert_eq!(h.dirs, vec![(6, false)], "0x3b0119/0x3b011e 的实参");
    }

    /// `0x3b030d` `movzx eax,word[rdi]` / `0x3b0310 xor eax,0x4f69` /
    /// `0x3b0315 movzx ecx,byte[rdi+2]` / `0x3b0319 xor ecx,0x53`：
    /// 三个立即数**反解**出 `"iOS"`（`0x4f69` 小端 = `i`,`O`；`0x53` = `S`），长度 3。
    #[test]
    fn ios_constant_is_the_three_immediates() {
        let b = media_path::IOS.as_bytes();
        assert_eq!(b.len(), 3, "0x3b0305 cmp qword [rsp+0x38],3");
        assert_eq!(u16::from_le_bytes([b[0], b[1]]), 0x4f69, "0x3b0310 的立即数");
        assert_eq!(b[2], 0x53, "0x3b0319 的立即数");
        assert_eq!(media_path::IOS, "iOS");
    }

    /// `0x3b03cc movabs rax,0x617768706172472f` + `0x3b03da mov byte [..+8],0x72`
    /// + `0x3b03e0 add rsi,9`：字面量 **9 字节**，逐字节 = 立即数的小端展开 + `0x72`。
    #[test]
    fn dir_prefix_is_the_movabs_nine_bytes() {
        let want: [u8; 9] = [0x2f, 0x47, 0x72, 0x61, 0x70, 0x68, 0x77, 0x61, 0x72];
        assert_eq!(u64::from_le_bytes(want[..8].try_into().unwrap()), 0x6177_6870_6172_472f);
        assert_eq!(media_path::DIR_PREFIX.as_bytes(), &want);
        assert_eq!(media_path::DIR_PREFIX.len(), 9, "0x3b03e0 add rsi,9");
        assert_eq!(media_path::DIR_PREFIX_RESERVE, 9, "0x3b0644 mov edx,9");
    }

    /// `0x3b0495 mov edx,0x16` = 22 = 传给 `globalize_path` 的字面量长度。
    #[test]
    fn media_dir_is_twenty_two_bytes() {
        assert_eq!(media_path::MEDIA_DIR.len(), 0x16);
        assert_eq!(media_path::MEDIA_DIR, "user://graphwar_media/");
        // `.rodata 0x1bda84` 起 22 字节必须与字面量逐字节相同（含尾斜杠）。
        let rodata = b"user://graphwar_media/level_replay";
        assert_eq!(&rodata[..0x16], media_path::MEDIA_DIR.as_bytes());
        assert_eq!(rodata[0x15], b'/');
        assert_eq!(b"user://graphwar_media".len(), 0x15, "21 字节会与 edx=0x16 矛盾");
    }

    /// 三处 `mov esi,0x37`（55）对应 `.rodata 0x1bdbd2` 起的 55 字节。
    #[test]
    fn display_error_is_fifty_five_bytes() {
        assert_eq!(media_path::DISPLAY_ERROR.len(), 0x37);
        assert_eq!(media_path::DISPLAY_ERROR,
                   "a Display implementation returned an error unexpectedly");
    }

    /// 0x1a602c 和 0x1a559e 分别给出日志前缀和内容。
    #[test]
    fn directory_log_is_from_root_line_904() {
        assert_eq!(media_path::LOG_SELF_LINE, 904);
        assert_eq!(media_path::LOG_BUFFER, permissions_result::LOG_BUFFER);
        assert_eq!(media_path::LOG_SAVE_PATH_KEY, "save_path = ");
        assert_eq!(media_path::LOG_SAVE_PATH_KEY.len(), 12);
    }

    /// `0x3b0235 lea rcx,[rbp*2]; add rcx,rbp` ⇒ 元素 3 个 qword = 24 字节 = `String`。
    #[test]
    fn log_element_stride_is_three_qwords() {
        assert_eq!(media_path::LOG_ELEM_STRIDE, 24);
        assert_eq!(media_path::LOG_ELEM_STRIDE, core::mem::size_of::<String>());
    }

    /// 非 iOS：目录 = `Os::get_system_dir_full(6,false)` 的结果（`0x3b0325` 那条 fallthrough）。
    #[test]
    fn non_ios_uses_the_system_dir_and_never_globalizes() {
        let mut h = host("Android");
        let p = GraphwarRootNode::get_media_storage_path(&mut h);
        assert_eq!(p, "DIR/Graphwar");
        assert!(h.globalized.is_empty(), "非 iOS 不该走 0x3b0463/0x3b049a");
        assert_eq!(h.log, ["[S] src/graphwar_root_node.rs:904 - save_path = DIR."]);
    }

    /// iOS：目录 = `ProjectSettings::globalize_path("user://graphwar_media")`（`0x3b049a`）。
    #[test]
    fn ios_uses_globalize_path_of_the_media_dir() {
        let mut h = host("iOS");
        let p = GraphwarRootNode::get_media_storage_path(&mut h);
        assert_eq!(h.globalized, vec!["user://graphwar_media/".to_string()],
            "0x3b0495 edx=0x16 ⇒ 只传前缀 22 字节");
        assert_eq!(p, "/abs/user://graphwar_media/", "iOS 分支不追加 /Graphwar");
        assert_eq!(h.log, ["[S] src/graphwar_root_node.rs:904 - save_path = DIR."]);
    }

    /// 平台名不是逐字节 `"iOS"`（大小写/长度不同）都走非 iOS 分支。
    #[test]
    fn ios_branch_needs_the_exact_three_bytes() {
        for os in ["ios", "IOS", "iOs", "iOSX", "iO"] {
            let mut h = host(os);
            let _ = GraphwarRootNode::get_media_storage_path(&mut h);
            assert!(h.globalized.is_empty(), "{os} 不该命中 0x3b0305..0x3b031f 的比较");
        }
    }

    #[test]
    fn directory_lookup_appends_a_log_line_without_replacing_previous_entries() {
        let mut h = host("Android");
        h.log.push("previous".into());
        let path = GraphwarRootNode::get_media_storage_path(&mut h);
        assert_eq!(path, "DIR/Graphwar");
        assert_eq!(h.log, ["previous", "[S] src/graphwar_root_node.rs:904 - save_path = DIR."]);
    }
