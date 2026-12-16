    use super::*;

    /// 一个记录型的假引擎：把每次调用按顺序记下来，值都透传。
    #[derive(Default)]
    struct FakeEngine {
        trace: Vec<String>,
        fail_upcast: bool,
    }

    impl SetupEngine for FakeEngine {
        fn gd_clone(&mut self, src: GdHandle) -> Option<GdHandle> {
            self.trace.push(format!("clone({:#x})", src.obj));
            Some(src)
        }
        fn upcast_ref(&mut self, src: GdHandle) -> Option<GdHandle> {
            self.trace.push(format!("upcast_ref({:#x})", src.obj));
            if self.fail_upcast { None } else { Some(src) }
        }
        fn get_node_by_name(&mut self, _base: GdHandle, name: &str) -> Option<GdHandle> {
            self.trace.push(format!("get_node({name})"));
            Some(GdHandle::new(0x1000, 0x2000))
        }
        fn to_godot(&mut self, src: GdHandle) -> Option<GdHandle> {
            self.trace.push("to_godot".into());
            Some(src)
        }
        fn set_texture(&mut self, icon: GdHandle, _tex: GdHandle) {
            self.trace.push(format!("set_texture({:#x})", icon.obj));
        }
        fn gd_touch(&mut self, _src: GdHandle) {
            self.trace.push("touch".into());
        }
    }

    /// 假模块容器，表查找按构造给值。
    #[derive(Default)]
    struct FakeModules {
        name_rows: Vec<(i32, OpaqueValue)>,
        empty_name_table: bool,
    }

    impl SetupModules for FakeModules {
        fn name_manager(&mut self) -> Option<ModuleSlot> { Some(ModuleSlot("name")) }
        fn rank_manager(&mut self) -> Option<ModuleSlot> { Some(ModuleSlot("rank")) }
        fn soldier_manager(&mut self) -> Option<ModuleSlot> { Some(ModuleSlot("soldier")) }
        fn team_manager(&mut self) -> Option<ModuleSlot> { Some(ModuleSlot("team")) }
        fn graphics_manager(&mut self) -> Option<ModuleSlot> { Some(ModuleSlot("graphics")) }
        fn name_row(&mut self, _m: ModuleSlot, index: i32) -> Option<OpaqueValue> {
            if self.empty_name_table { return None; }
            self.name_rows.iter().find(|(k, _)| *k == index).map(|(_, v)| *v)
        }
        fn rank_row(&mut self, _m: ModuleSlot, _rank: u32) -> Option<OpaqueValue> { Some(OpaqueValue::default()) }
        fn get_team(&mut self, _m: ModuleSlot, _t: u32) -> Option<ModuleSlot> { Some(ModuleSlot("team")) }
        fn soldier_slots(&mut self, _m: ModuleSlot, _t: ModuleSlot) -> Vec<bool> {
            vec![true, true, false, false, false]
        }
        fn apply_name_row(&mut self, _label: GdHandle, _row: OpaqueValue) {}
    }

    /// FDE 表逐条自洽：`fde_hi - fde_lo == size`，且 9 条地址互不相同。
    #[test]
    fn f3_anchor_table_is_self_consistent() {
        assert_eq!(F3_ANCHORS.len(), 9, "本批 9 条");
        for (i, (va, lo, hi, size, name, ev)) in F3_ANCHORS.iter().enumerate() {
            assert_eq!(va, lo, "{name}：vaddr 必须就是 FDE 起点");
            assert_eq!(hi - lo, *size as u64, "{name}：size 与 FDE 范围必须一致");
            for (va2, ..) in &F3_ANCHORS[i + 1..] {
                assert_ne!(va, va2, "地址不许重复");
            }
            assert!(
                !matches!(ev, Evidence::Inferred | Evidence::Unknown) || name.contains("候选") || name.contains("实例"),
                "{name}：非观测档必须在名字里标明"
            );
        }
    }

    /// `.rodata` 字面量的长度必须等于字符串自身长度（**逐位**自校验）。
    ///
    /// 真值：`lea` 目标 + 紧随的 `mov r<n>d,<leg>` 立即数（本轮已用
    /// `loc_xrefs.Elf.read(va,len)` 逐条读出来核对过）。
    #[test]
    fn node_name_literal_lengths_match_the_bytes() {
        for (name, _va, len) in NODE_NAME_LITERALS {
            assert_eq!(name.len(), *len, "{name}：立即数长度必须等于串长");
        }
        for (op, _va, len) in GD_OP_LITERALS {
            assert_eq!(op.len(), *len, "{op}：立即数长度必须等于串长");
        }
        // 0x2f = 47（0x4c20b0 mov esi,0x2f）
        assert_eq!(MSG_UPCAST_FAILED.len(), 47);
    }

    /// `update_name` 的节点名必须是 `PlayerNameLabel`（`0x4c1ef3` + 15 字节立即数）。
    #[test]
    fn update_name_asks_for_the_player_name_label() {
        let mut e = FakeEngine::default();
        let mut m = FakeModules { name_rows: vec![(2, OpaqueValue::default())], ..Default::default() };
        SetupControlIntent::update_name(&mut e, &mut m, 2, GdHandle::new(0x10, 0x20));
        assert!(e.trace.iter().any(|s| s == "get_node(PlayerNameLabel)"), "{:?}", e.trace);
        // 0x4c1ebe "clone"(5) 先于 0x4c1ef3 get_node
        let clone_at = e.trace.iter().position(|s| s.starts_with("clone")).unwrap();
        let node_at = e.trace.iter().position(|s| s == "get_node(PlayerNameLabel)").unwrap();
        assert!(clone_at < node_at);
    }

    /// 空表（`0x4c1f37 cmp qword [r14+0x48],0`）⇒ 不往下走、也不 panic。
    #[test]
    fn update_name_with_empty_name_table_does_nothing_extra() {
        let mut e = FakeEngine::default();
        let mut m = FakeModules { empty_name_table: true, ..Default::default() };
        SetupControlIntent::update_name(&mut e, &mut m, 0, GdHandle::new(0x10, 0x20));
        assert!(!e.trace.iter().any(|s| s == "touch"), "{:?}", e.trace);
    }

    /// `update_rank` 的 `set_texture` 必须**恰好 3 次**（`0x4c235f`/`0x4c2509`/`0x4c2639`）。
    #[test]
    fn update_rank_sets_three_texture_layers() {
        let mut e = FakeEngine::default();
        let mut m = FakeModules::default();
        SetupControlIntent::update_rank(&mut e, &mut m, 5, GdHandle::new(0x10, 0x20));
        assert_eq!(e.trace.iter().filter(|s| s.starts_with("set_texture")).count(), 3);
        assert_eq!(RANK_ICON_LAYERS, 3);
        assert!(e.trace.iter().any(|s| s == "get_node(RankIcon)"));
    }

    /// `update_soldiers` 取的容器与 4 个图标名（顺序 = `.rodata` 顺序）。
    #[test]
    fn update_soldiers_walks_the_four_icon_names_in_order() {
        let mut e = FakeEngine::default();
        let mut m = FakeModules::default();
        SetupControlIntent::update_soldiers(&mut e, &mut m, 1, GdHandle::new(0x10, 0x20));
        let names: Vec<&str> = e.trace.iter().filter_map(|s| s.strip_prefix("get_node(").and_then(|r| r.strip_suffix(')'))).collect();
        assert_eq!(names.first().copied(), Some("SoldierIconContainer"));
        let icons: Vec<&str> = names.iter().skip(1).copied().collect();
        assert_eq!(icons, vec!["SkinIcon", "FaceIcon", "HatIcon", "EmptyIcon"]);
        assert_eq!(SOLDIER_ICON_ORDER.to_vec(), icons);
    }

    #[test]
    fn entry_buttons_follow_registration_order() {
        assert_eq!(EntryButtonKind::ALL.map(EntryButtonKind::node_name), ENTRY_BUTTONS);
    }

    /// `upcast_ref` 失败 ⇒ 原版走 `MSG_UPCAST_FAILED` 的 panic 臂（`0x4c208a`）。
    #[test]
    #[should_panic(expected = "Upcast failed")]
    fn upcast_failure_panics_with_the_binary_message() {
        let mut e = FakeEngine { fail_upcast: true, ..Default::default() };
        let mut m = FakeModules::default();
        SetupControlIntent::update_name(&mut e, &mut m, 0, GdHandle::new(0x10, 0x20));
    }

    /// `clear_state` 的**纯逻辑**部分：聊天日志清空 + 两个图标键复位到 `0_u8`。
    ///
    /// 期望值来自指令：`0x4c1b46`/`0x4c1c98` 的 `mov byte [rsp+0x18],0`（键 = 0），
    /// `+0xc0`/`+0xe0` 两个按钮字段（`0x4c1c3f`/`0x4c6adc`）。
    #[test]
    fn clear_state_clears_chat_log_and_resets_both_icon_keys() {
        let mut chat_log = vec!["hello".to_owned(), "world".to_owned()];
        let mut icon_keys = [7_u8, 9_u8];
        let reset = clear_state_pure(&mut chat_log, &mut icon_keys);
        assert!(chat_log.is_empty(), "聊天记录必须清空");
        assert_eq!(icon_keys, [CLEAR_STATE_DEFAULT_ICON_KEY; 2]);
        assert_eq!(CLEAR_STATE_DEFAULT_ICON_KEY, 0);
        assert_eq!(reset, 2, "+0xc0 / +0xe0 两个按钮各复位一次");
        // 偏移与键值都是指令证据，不许改。
        assert_eq!(CLEAR_STATE_CHAT_OFFSET, 0x118);
        assert_eq!(CLEAR_STATE_ICON_BUTTON_OFFSETS, [0xc0, 0xe0]);
        // 幂等：已经空了再清一次也不 panic。
        assert_eq!(clear_state_pure(&mut chat_log, &mut icon_keys), 2);
        assert!(chat_log.is_empty());
    }

    /// **T98**：`clear_state` / `enable_play_chat_button` / `on_visibility_change` 三条**只在 arm64
    /// 2.0.60 里有真名**的手写方法 —— 地址与 `st_size` 都来自 `.symtab`（观测），不许改。
    ///
    /// 复算：
    /// ```bash
    /// readelf -sW .reference/steam/android-2.0.60/libgraphwarrust.so | grep -E 'clear_state|enable_play_chat_button|on_visibility_change'
    /// ```
    #[test]
    fn arm64_only_hand_written_methods_keep_their_symbol_evidence() {
        assert_eq!(FN_CLEAR_STATE_ARM64, 0x4c_6878);
        assert_eq!(FN_CLEAR_STATE_ARM64_SIZE, 804);
        assert_eq!(FN_ENABLE_PLAY_CHAT_BUTTON_ARM64, 0x4c_a2f4);
        assert_eq!(FN_ENABLE_PLAY_CHAT_BUTTON_ARM64_SIZE, 76);
        assert_eq!(FN_ON_VISIBILITY_CHANGE_ARM64, 0x4c_91e4);
        assert_eq!(FN_ON_VISIBILITY_CHANGE_ARM64_SIZE, 140);
        // 76 B 是本模块 52 条里最小的一条（`fixtures/gap_setup.tsv` 里 `arm64_size` 列的最小值）
        assert!(FN_ENABLE_PLAY_CHAT_BUTTON_ARM64_SIZE < FN_ON_VISIBILITY_CHANGE_ARM64_SIZE);
        assert!(FN_ON_VISIBILITY_CHANGE_ARM64_SIZE < FN_CLEAR_STATE_ARM64_SIZE);
    }

    /// **T98**：`on_visibility_change` 的 `call_deferred` 方法名 = `.rodata 0x1a1617`，长度 **18**。
    ///
    /// 期望值来自指令：`0x4c9228 mov w2,#0x12`（= 18）+ 该地址的字节（`force_title_update`）。
    /// 复算：`python3 -c "d=open('.reference/steam/android-2.0.60/libgraphwarrust.so','rb').read(); print(d[0x1a1617:0x1a1617+18])"`
    #[test]
    fn deferred_title_update_name_matches_the_rodata_literal() {
        assert_eq!(DEFERRED_FORCE_TITLE_UPDATE, "force_title_update");
        assert_eq!(DEFERRED_FORCE_TITLE_UPDATE.len(), 18);
    }

    /// **T98**：`enable_play_chat_button` 的极性 —— arm64 `0x4ca32c eor w1,w19,#1` ⇒ `!enabled`。
    ///
    /// 这条断言能挡住"写成 `set_disabled(enabled)`"的那类镜像错误（本项目的 `update_sprite` 漏 `k`
    /// 就是同一类 bug，见 `docs/06-verification.md` (6-58)）。
    #[test]
    fn enable_play_chat_button_polarity_is_inverted() {
        assert!(!play_chat_button_disabled(true), "enabled=true ⇒ disabled=false");
        assert!(play_chat_button_disabled(false), "enabled=false ⇒ disabled=true");
    }

    /// **T98**：`play/chat` 按钮的节点名是 11 个 `get_node` 串表里的那一项（`观测`）；绑定是推断。
    ///
    /// ⚠️ `ALL_GET_NODE_NAMES` 住在 `mod node_class`（gdext 壳，`cfg(feature = "gdext-bindings")`）
    /// ⇒ 这条断言也**只能**在打开该 feature 时跑（否则它不可见）。它同时是对 `pub use` 抬平的检查。
    #[cfg(feature = "gdext-bindings")]
    #[test]
    fn play_chat_button_node_name_is_from_the_get_node_table() {
        assert_eq!(PLAY_CHAT_BUTTON_NODE, "ChatButtonPlay");
        assert!(
            ALL_GET_NODE_NAMES.contains(&PLAY_CHAT_BUTTON_NODE),
            "名字必须来自 ready 的 11 个 get_node 串表（不许另造）"
        );
    }

    /// 三条宏产物 / 未定名的常量：`.text` 里的内嵌函数指针与 GOT 槽被调者。
    #[test]
    fn macro_generated_and_unknown_entries_keep_their_instruction_evidence() {
        assert_eq!(INNER_INIT_V1_PTRS, (0x40_d3a0, 0x41_5560));
        assert_eq!(INNER_INIT_V2_PTRS, (0x40_dac0, 0x40_e6c0));
        assert_eq!(REGISTER_CONSTANTS_PTRS, (0x4d_98d0, 0x4d_9820));
        assert_eq!(FN_REQUEST_LOCK_CHANGE, 0x51_7490);
        assert_eq!(LOCK_BUTTON_CLIENT_QUEUE_OFFSET, 0x1f8);
        assert_eq!(INNER_INIT_SEQUENCE.len(), 4);
    }
