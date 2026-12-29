    use super::*;
    use crate::_scaffold::re_meta::graphwar_root_node::{
        constructor_init_fields, decode_init_word, field, CONSTRUCTOR_IMM_STORES,
        FN_CHECK_SAVE_LEVEL, FN_COMMAND_BUS, FN_CONSTRUCT, FN_READY, FN_SCREEN_GET,
        FN_SHOW_SCREEN, FN_STATE_MACHINE, INIT_WORD_1702, MODULE_FUNCS, READY_NODES,
        READY_POOL_LITERALS, SCREENS_MAP_OFFSET, SCREEN_TABLE,
    };

    /// 记录宿主动作的顺序，用来验证 `call_deferred` 先于 `set_visible`。
    #[derive(Default)]
    struct Recorder {
        log: Vec<String>,
        play_visible: bool,
        asks: usize,
    }

    impl ScreenHost for Recorder {
        fn set_visible(&mut self, screen: &str, visible: bool) {
            self.log.push(format!("visible {screen} {}", visible as u8));
        }
        fn call_deferred(&mut self, method: &str) {
            self.log.push(format!("deferred {method}"));
        }
        fn play_screen_visible(&self) -> bool {
            self.play_visible
        }
    }

    /// 包一层，统计 `play_screen_visible` 被问了几次（原版只在 `PlayScreen` 分支问）。
    struct CountingHost {
        inner: Recorder,
        asked: std::cell::Cell<usize>,
    }

    impl ScreenHost for CountingHost {
        fn set_visible(&mut self, screen: &str, visible: bool) {
            self.inner.set_visible(screen, visible);
        }
        fn call_deferred(&mut self, method: &str) {
            self.inner.call_deferred(method);
        }
        fn play_screen_visible(&self) -> bool {
            self.asked.set(self.asked.get() + 1);
            self.inner.play_visible
        }
    }

    #[test]
    fn screen_len_matches_name_bytes() {
        for s in ALL_SCREENS {
            assert_eq!(
                s.len() as usize,
                s.name().len(),
                "{} 的长度必须等于字节数",
                s.name()
            );
            assert!(!s.name().is_empty());
        }
    }

    #[test]
    fn screen_table_matches_enum() {
        assert_eq!(SCREEN_TABLE.len(), ALL_SCREENS.len());
        for (i, s) in ALL_SCREENS.iter().enumerate() {
            let (name, addr, len, site) = SCREEN_TABLE[i];
            assert_eq!(name, s.name(), "第 {i} 项名字");
            assert_eq!(addr, s.addr(), "{} 的 .rodata 地址", s.name());
            assert_eq!(len, s.len(), "{} 的字节长度", s.name());
            assert_eq!(site, s.len_immediate_site(), "{} 的长度立即数", s.name());
        }
    }

    #[test]
    fn screen_addr_and_len_are_the_verified_ones() {
        // 逐条对上 `.rodata`：`readv.py <addr>` 读回的字节 == 名字；长度 == 字节数。
        // 与 docs/16 §15.10 的表一致；EndGamePopUp 是 12（旧表写 11，是错的）。
        let want: [(&str, u64, u32); 15] = [
            ("MainMenu", 0x19fc70, 8),
            ("Campaign", 0x19fcc0, 8),
            ("LanLobby", 0x19f380, 8),
            ("GameSetup", 0x1bda32, 9),
            ("PlayScreen", 0x1bd92b, 10),
            ("ReplayLobby", 0x1bdaec, 11),
            ("PlayerScreen", 0x1bdb2f, 12),
            ("ChatPopUp", 0x1c39ee, 9),
            ("JoinIpPopUp", 0x1bdaf7, 11),
            ("AddBotPopUp", 0x1bdb02, 11),
            ("ConfirmPlayExitPopUp", 0x1bdb0d, 20),
            ("JoinLevelPopUp", 0x1bdb21, 14),
            ("ConnectingPopUp", 0x1bda23, 15),
            ("EndGamePopUp", 0x1bda3b, 12),
            ("DisconnectedPopUp", 0x1bda73, 17),
        ];
        for ((n, a, l), s) in want.iter().zip(ALL_SCREENS.iter()) {
            assert_eq!(*n, s.name());
            assert_eq!(*a, s.addr());
            assert_eq!(*l, s.len());
        }
    }

    /// `.rodata` 里的紧邻关系是长度的**第二个独立来源**：`addr + len` 必须
    /// 正好等于下一个字面量的起点。
    #[test]
    fn screen_addr_plus_len_hits_next_literal() {
        let pairs = [
            (Screen::PlayScreen, "ScreensControl", 0x1bd935u64),
            (Screen::ConnectingPopUp, "GameSetup", 0x1bda32u64),
            (Screen::GameSetup, "EndGamePopUp", 0x1bda3bu64),
            (Screen::ReplayLobby, "JoinIpPopUp", 0x1bdaf7u64),
            (Screen::JoinIpPopUp, "AddBotPopUp", 0x1bdb02u64),
            (Screen::AddBotPopUp, "ConfirmPlayExitPopUp", 0x1bdb0du64),
            (Screen::ConfirmPlayExitPopUp, "JoinLevelPopUp", 0x1bdb21u64),
            (Screen::JoinLevelPopUp, "PlayerScreen", 0x1bdb2fu64),
            (Screen::PlayerScreen, "LevelTitleLabel", 0x1bdb3bu64),
        ];
        for (s, next_name, next_addr) in pairs {
            assert_eq!(
                s.addr() + s.len() as u64,
                next_addr,
                "{} 之后应当紧接着 {next_name}",
                s.name()
            );
        }
    }

    #[test]
    fn screen_name_round_trip_both_ways() {
        assert_eq!(ALL_SCREENS.len(), 15);
        for s in ALL_SCREENS {
            assert_eq!(Screen::from_name(s.name()), Ok(s), "{} 往返", s.name());
            assert_eq!(s.name().parse::<Screen>(), Ok(s));
            assert_eq!(Screen::try_from(s.name()), Ok(s));
            assert_eq!(s.to_string(), s.name());
        }
        // 15 个名字互不相同（双向唯一）
        let mut names: Vec<&str> = ALL_SCREENS.iter().map(|s| s.name()).collect();
        names.sort_unstable();
        names.dedup();
        assert_eq!(names.len(), 15);
    }

    #[test]
    fn unknown_screen_name_is_an_error_not_a_panic() {
        for bad in [
            "",
            "playScreen",
            "PlayScren",
            "MainMenu ",
            " MainMenu",
            "background",
            "ScreensControl",
            "IAP_holder",
            "Ad_holder",
            "player_settings",
        ] {
            assert_eq!(Screen::from_name(bad), Err(UnknownScreenName), "{bad:?}");
            assert!(bad.parse::<Screen>().is_err(), "{bad:?}");
        }
        // 非屏的节点名不能被当成屏
        for n in READY_NODES {
            assert!(Screen::from_name(n.name).is_err(), "{} 不是屏", n.name);
        }
        assert!(Screen::from_name(SPECIAL_MAP_KEYS[0]).is_err());
        assert!(Screen::from_name(SPECIAL_MAP_KEYS[1]).is_ok());
        assert!(!UnknownScreenName.to_string().is_empty());
    }

    #[test]
    fn len_immediate_sites_are_inside_referencing_functions() {
        // 长度立即数必须落在引用了该屏名的函数里：0x3a5760 或 0x3b0830 两段之内。
        for s in ALL_SCREENS {
            if let Some(site) = s.len_immediate_site() {
                assert!(
                    (0x3a_5760..0x3a_a6a0).contains(&site) || (0x3b_0830..0x3b_4ec0).contains(&site),
                    "{} 的长度立即数 {site:#x} 不在已知引用函数里",
                    s.name()
                );
            } else {
                assert!(
                    matches!(s, Screen::ChatPopUp),
                    "{} 不该缺长度证据",
                    s.name()
                );
            }
        }
    }

    #[test]
    fn popup_grouping_is_7_plus_8() {
        let popups = ALL_SCREENS.iter().filter(|s| s.is_popup_by_name()).count();
        assert_eq!(popups, 8, "8 个叠层弹窗");
        assert_eq!(ALL_SCREENS.len() - popups, 7, "=> 7 个基础屏");
        assert!(Screen::ConfirmPlayExitPopUp.is_popup_by_name());
        assert!(Screen::ChatPopUp.is_popup_by_name());
        assert!(!Screen::PlayScreen.is_popup_by_name());
        assert!(!Screen::MainMenu.is_popup_by_name());
    }

    #[test]
    fn ready_nodes_are_three_and_not_screens() {
        assert_eq!(READY_NODES.len(), 3);
        let want = [
            ("ScreensControl", 0x1bd935u64, 14u32),
            ("IAP_holder", 0x1bd943, 10),
            ("Ad_holder", 0x1bd94d, 9),
        ];
        for (n, (name, addr, len)) in READY_NODES.iter().zip(want.iter()) {
            assert_eq!(n.name, *name);
            assert_eq!(n.addr, *addr);
            assert_eq!(n.len, *len);
            assert_eq!(n.name.len(), *len as usize);
            assert!(Screen::from_name(n.name).is_err(), "{} 不是屏", n.name);
            // 三条指令的先后：lea < 长度 < 取节点
            assert!(n.lea_site < n.len_site, "{} 的 lea 在长度之前", n.name);
            assert!(n.len_site < n.call_site, "{} 的长度在调用之前", n.name);
        }
        // 三个 holder 在 .rodata 里首尾相接
        assert_eq!(READY_NODES[0].addr + READY_NODES[0].len as u64, READY_NODES[1].addr);
        assert_eq!(READY_NODES[1].addr + READY_NODES[1].len as u64, READY_NODES[2].addr);
    }

    #[test]
    fn ready_pool_literals_are_contiguous_in_rodata() {
        for w in READY_POOL_LITERALS.windows(2) {
            let (n0, a0, l0) = w[0];
            let (n1, a1, l1) = w[1];
            assert_eq!(a0 + l0 as u64, a1, "{n0} 之后应当紧接着 {n1}");
            assert_eq!(n0.len(), l0 as usize, "{n0} 的长度");
            assert_eq!(n1.len(), l1 as usize, "{n1} 的长度");
        }
    }

    #[test]
    fn commands_round_trip_and_lengths() {
        assert_eq!(ALL_COMMANDS.len(), 12);
        for c in ALL_COMMANDS {
            assert_eq!(Command::from_name(c.as_str()), Some(c));
            assert_eq!(
                c.as_str().len(),
                c.len() as usize,
                "{} 长度必须等于字节数",
                c.as_str()
            );
            assert_eq!(c.to_string(), c.as_str());
        }
        assert_eq!(Command::from_name("PlayScreen"), None);
        assert_eq!(Command::from_name("ADD_BOT"), None);
        assert_eq!(Command::from_name(""), None);
        // 12 条互不相同
        let mut v: Vec<&str> = ALL_COMMANDS.iter().map(|c| c.as_str()).collect();
        v.sort_unstable();
        v.dedup();
        assert_eq!(v.len(), 12);
    }

    #[test]
    fn command_windows_pin_the_key_length() {
        for c in ALL_COMMANDS {
            let ev = c.evidence();
            let width = if c.len() >= 8 { 8 } else { 4 };
            assert_eq!(
                c.len() as usize - width,
                ev.second_offset as usize,
                "{} 的第二窗口偏移",
                c.as_str()
            );
            // 两次 mov 的先后
            assert!(ev.second_window > ev.first_window, "{}", c.as_str());
            // 两条窗口立即数的间距：8 字节窗口 0xe（movabs+movabs），4 字节窗口 9
            let gap = if width == 8 { 0xe } else { 0x9 };
            assert_eq!(
                ev.second_window - ev.first_window,
                gap,
                "{} 的两窗口间距",
                c.as_str()
            );
            // 全都在命令总线里
            assert!((FN_COMMAND_BUS..FN_COMMAND_BUS + 0x4690).contains(&ev.first_window));
            assert!((FN_COMMAND_BUS..FN_COMMAND_BUS + 0x4690).contains(&ev.second_window));
        }
    }

    #[test]
    fn command_keys_are_the_verified_ones() {
        let want: [(&str, u8); 12] = [
            ("player_settings", 15),
            ("start_level", 11),
            ("multiplayer", 11),
            ("create_game", 11),
            ("toggle_mute", 11),
            ("exit_campaign", 13),
            ("ask_exit_play", 13),
            ("cancel_add_bot", 14),
            ("exit_lan_lobby", 14),
            ("cancel_join_ip", 14),
            ("add_bot", 7),
            ("join_ip", 7),
        ];
        for (c, (k, l)) in ALL_COMMANDS.iter().zip(want.iter()) {
            assert_eq!(c.as_str(), *k);
            assert_eq!(c.len(), *l);
        }
        // 旧表把第 7 条写成 exit_ask_play —— 词序反了，这里钉住正确写法
        assert_ne!(Command::AskExitPlay.as_str(), "exit_ask_play");
    }

    #[test]
    fn layout_offsets_match_docs() {
        assert_eq!(field::GATE_A, 0x1702);
        assert_eq!(field::GATE_B, 0x1703);
        assert_eq!(field::CURRENT_SCREEN, 0x1704);
        assert_eq!(field::GAME_STATE, 0x1705);
        assert_eq!(SCREENS_MAP_OFFSET, 0x1638);
        assert_eq!(field::SCREENS as u64, SCREENS_MAP_OFFSET);
        // 4 个连写字段必须连续
        assert_eq!(field::GATE_B, field::GATE_A + 1);
        assert_eq!(field::CURRENT_SCREEN, field::GATE_A + 2);
        assert_eq!(field::GAME_STATE, field::GATE_A + 3);
        // 屏表的四个字段（控制字节 / mask / 条目数 / hasher）
        assert_eq!(SCREENS_MAP_OFFSET + 0x18, 0x1650);
        assert_eq!(SCREENS_MAP_OFFSET + 0x20, 0x1658);
    }

    #[test]
    fn constructor_init_word_decodes_to_00_00_01_08() {
        let f = constructor_init_fields();
        assert!(!f.gate_a);
        assert!(!f.gate_b);
        assert_eq!(f.current_screen, 1);
        assert_eq!(f.game_state, 8);
        assert_eq!(INIT_WORD_1702, 0x0801_0000);
        // 小端拆字节：最低字节 -> 最低地址
        assert_eq!(INIT_WORD_1702.to_le_bytes(), [0x00, 0x00, 0x01, 0x08]);
        // 拆解方向必须对（否则 4 个字段会整体错位）
        assert!(decode_init_word(0x0000_0001).gate_a);
        assert!(decode_init_word(0x0000_0100).gate_b);
        assert_eq!(decode_init_word(0x0001_0000).current_screen, 1);
        assert_eq!(decode_init_word(0x0100_0000).game_state, 1);
        assert_eq!(decode_init_word(0).game_state, 0);
    }

    #[test]
    fn constructor_immediate_stores_are_consistent() {
        let mut offs: Vec<usize> = CONSTRUCTOR_IMM_STORES.iter().map(|(_, o, _)| *o).collect();
        let n = offs.len();
        offs.sort_unstable();
        offs.dedup();
        assert_eq!(offs.len(), n, "偏移不得重复");
        let w = CONSTRUCTOR_IMM_STORES
            .iter()
            .find(|(_, o, _)| *o == field::GATE_A)
            .expect("0x1702 必须在这张表里");
        assert_eq!(w.2 as u32, INIT_WORD_1702);
        for (site, _, _) in CONSTRUCTOR_IMM_STORES {
            assert!(
                (FN_CONSTRUCT..FN_READY).contains(&site),
                "{site:#x} 不在构造体热路径里"
            );
        }
        // 主开关的 0 值不在「立即数写入」表里也无妨（它在 0x3a2b25，值是 0）：
        // 这里只断言表里 0x58 那条确实是 0。
        let m = CONSTRUCTOR_IMM_STORES
            .iter()
            .find(|(_, o, _)| *o == 0x58)
            .expect("0x58 在表里");
        assert_eq!(m.2, 0);
    }

    #[test]
    fn screen_swap_truth_table() {
        use ScreenSwap::*;
        // 命中且不是 PlayScreen -> Show
        assert_eq!(screen_swap("Campaign", "Campaign", false, false), Show);
        assert_eq!(screen_swap("MainMenu", "MainMenu", true, true), Show);
        // PlayScreen 命中：仅当隐藏 → 可见（play_screen_visible == false）且 ads_slot 为真才拆广告
        assert_eq!(screen_swap("PlayScreen", "PlayScreen", false, false), Show);
        assert_eq!(screen_swap("PlayScreen", "PlayScreen", false, true), Show);
        assert_eq!(screen_swap("PlayScreen", "PlayScreen", true, true), Show);
        assert_eq!(
            screen_swap("PlayScreen", "PlayScreen", true, false),
            ShowAndDestroyAdView
        );
        // PlayScreen 未命中
        assert_eq!(screen_swap("PlayScreen", "Campaign", false, true), Hide);
        assert_eq!(screen_swap("PlayScreen", "Campaign", true, false), Hide);
        assert_eq!(
            screen_swap("PlayScreen", "Campaign", true, true),
            HideAndCreateAdView
        );
        // background：未命中什么都不做，命中则显示
        assert_eq!(screen_swap("background", "Campaign", true, true), Leave);
        assert_eq!(screen_swap("background", "background", true, true), Show);
        // 其它未命中 -> Hide
        assert_eq!(screen_swap("Campaign", "MainMenu", true, true), Hide);
    }

    #[test]
    fn screen_swap_accessors() {
        assert_eq!(ScreenSwap::Leave.visible(), None);
        assert_eq!(ScreenSwap::Leave.deferred_method(), None);
        assert_eq!(ScreenSwap::Hide.visible(), Some(false));
        assert_eq!(ScreenSwap::Show.visible(), Some(true));
        assert_eq!(
            ScreenSwap::HideAndCreateAdView.deferred_method(),
            Some("create_ad_view")
        );
        assert_eq!(
            ScreenSwap::ShowAndDestroyAdView.deferred_method(),
            Some("destroy_ad_view")
        );
        assert_eq!(ScreenSwap::HideAndCreateAdView.visible(), Some(false));
        assert_eq!(ScreenSwap::ShowAndDestroyAdView.visible(), Some(true));
        assert_eq!(ScreenSwap::Hide.deferred_method(), None);
        assert_eq!(ScreenSwap::Show.deferred_method(), None);
    }

    #[test]
    fn ad_view_method_offsets_match_rodata() {
        assert_eq!(AD_VIEW_METHODS[0], "create_ad_view");
        assert_eq!(AD_VIEW_METHODS[1], "destroy_ad_view");
        let a = READY_POOL_LITERALS[6];
        let b = READY_POOL_LITERALS[7];
        assert_eq!(a.0, AD_VIEW_METHODS[0]);
        assert_eq!(b.0, AD_VIEW_METHODS[1]);
        assert_eq!(a.2 as usize, a.0.len());
        assert_eq!(b.2 as usize, b.0.len());
        assert_eq!(a.1, 0x1bd9c1);
        assert_eq!(b.1, 0x1bd9cf);
    }

    #[test]
    fn special_keys_are_exactly_background_and_play_screen() {
        assert_eq!(SPECIAL_MAP_KEYS[0], "background");
        assert_eq!(SPECIAL_MAP_KEYS[1], "PlayScreen");
        // PlayScreen 就是 Screen 里那个；background 不是屏
        assert_eq!(Screen::from_name(SPECIAL_MAP_KEYS[1]), Ok(Screen::PlayScreen));
        assert!(Screen::from_name(SPECIAL_MAP_KEYS[0]).is_err());
    }

    #[test]
    fn plan_keeps_entry_order_and_covers_all_entries() {
        let entries = ["MainMenu", "PlayScreen", "background", "Campaign"];
        let plan = screen_swap_plan(&entries, "Campaign", false, true);
        assert_eq!(plan.len(), 4);
        assert_eq!(plan[0], ("MainMenu", ScreenSwap::Hide));
        assert_eq!(plan[1], ("PlayScreen", ScreenSwap::Hide));
        assert_eq!(plan[2], ("background", ScreenSwap::Leave));
        assert_eq!(plan[3], ("Campaign", ScreenSwap::Show));
    }

    #[test]
    fn apply_writes_deferred_before_visible() {
        let mut h = Recorder {
            log: vec![],
            play_visible: true,
            asks: 0,
        };
        apply_screen_swap(&mut h, "PlayScreen", ScreenSwap::ShowAndDestroyAdView);
        assert_eq!(
            h.log,
            vec!["deferred destroy_ad_view", "visible PlayScreen 1"]
        );
        // Leave 一条都不写
        let mut h2 = Recorder::default();
        apply_screen_swap(&mut h2, "background", ScreenSwap::Leave);
        assert!(h2.log.is_empty());
    }

    #[test]
    fn apply_show_screen_matches_the_loop() {
        let entries = ["MainMenu", "PlayScreen", "Campaign", "background"];
        let mut h = Recorder {
            log: vec![],
            play_visible: true,
            asks: 0,
        };
        apply_show_screen(&mut h, &entries, "MainMenu", true);
        // PlayScreen 未命中 + ads_slot + play 可见 -> 先建广告再隐藏；background 不动。
        assert_eq!(
            h.log,
            vec![
                "visible MainMenu 1",
                "deferred create_ad_view",
                "visible PlayScreen 0",
                "visible Campaign 0",
            ]
        );
    }

    #[test]
    fn apply_show_screen_asks_play_visibility_only_for_play_screen() {
        let entries = ["MainMenu", "Campaign"];
        let mut h = CountingHost {
            inner: Recorder::default(),
            asked: std::cell::Cell::new(0),
        };
        apply_show_screen(&mut h, &entries, "MainMenu", true);
        assert_eq!(h.asked.get(), 0, "没有 PlayScreen 条目就不该问");
        let entries = ["MainMenu", "PlayScreen"];
        let mut h = CountingHost {
            inner: Recorder::default(),
            asked: std::cell::Cell::new(0),
        };
        apply_show_screen(&mut h, &entries, "MainMenu", true);
        assert_eq!(h.asked.get(), 1, "有 PlayScreen 条目就问一次");
    }

    #[test]
    fn module_funcs_are_twenty_three_unique() {
        assert_eq!(MODULE_FUNCS.len(), 23);
        let mut v = MODULE_FUNCS.to_vec();
        v.sort_unstable();
        v.dedup();
        assert_eq!(v.len(), 23, "23 条必须互不相同");
        assert!(!MODULE_FUNCS.contains(&FN_CONSTRUCT), "构造器不在那 23 条里");
        for f in [FN_READY, FN_STATE_MACHINE, FN_COMMAND_BUS, FN_CHECK_SAVE_LEVEL] {
            assert!(MODULE_FUNCS.contains(&f), "{f:#x} 应当是可归属函数");
        }
        // 全部落在 .text（0x37b940 .. 0x94eb84）
        for f in MODULE_FUNCS {
            assert!((0x37_b940..0x94_eb84).contains(&f), "{f:#x}");
        }
        // 0x3af850 / 0x3af700 没有 panic 锚，因此不在清单里 —— 但它们确实在模块区间内
        assert!(!MODULE_FUNCS.contains(&FN_SHOW_SCREEN));
        assert!(!MODULE_FUNCS.contains(&FN_SCREEN_GET));
        for f in [FN_SHOW_SCREEN, FN_SCREEN_GET] {
            assert!((0x3a_2e10..0x3b_4ec0).contains(&f), "{f:#x}");
        }
    }
