    use super::*;
    use crate::_scaffold::re_meta::graphwar_setup_control::{
        Evidence, F3_ANCHORS, FN_CLEAR_STATE_ARM64, FN_CLEAR_STATE_ARM64_SIZE,
        FN_ENABLE_PLAY_CHAT_BUTTON_ARM64, FN_ENABLE_PLAY_CHAT_BUTTON_ARM64_SIZE,
        FN_ON_VISIBILITY_CHANGE_ARM64, FN_ON_VISIBILITY_CHANGE_ARM64_SIZE,
        FN_REQUEST_LOCK_CHANGE, FN_SETUP_CALLBACK_WRITER, FN_SETUP_INHERENT_IMPL,
        FN_SETUP_REGISTER_CONSTANTS, FN_SETUP_TRAIT_IMPL, GD_OP_LITERALS, INNER_INIT_SEQUENCE,
        INNER_INIT_V1_PTRS, INNER_INIT_V2_PTRS, LOCK_BUTTON_CLIENT_QUEUE_OFFSET,
        MSG_UPCAST_FAILED, NODE_NAME_LITERALS, SETUP_CALLBACKS,
    };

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

    #[test]
    fn entry_buttons_follow_registration_order() {
        assert_eq!(
            EntryButtonKind::ALL.map(EntryButtonKind::node_name),
            ["ChangeTeamButton", "RemovePlayerButton", "AddSoldierButton", "RemoveSoldierButton"]
        );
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
    /// The view lookup table is available to the debug Godot bindings.
    #[cfg(feature = "gdext-bindings")]
    #[test]
    fn play_chat_button_node_name_is_from_the_get_node_table() {
        assert_eq!(PLAY_CHAT_BUTTON_NODE, "ChatButtonPlay");
        assert!(
            ALL_GET_NODE_NAMES.contains(&PLAY_CHAT_BUTTON_NODE),
            "名字必须来自 ready 的 11 个 get_node 串表（不许另造）"
        );
    }

    #[test]
    fn setup_registration_roles_match_the_executed_callbacks() {
        let linux = include_str!("../../fixtures/gdext_registration.tsv")
            .lines()
            .find(|row| row.starts_with("linux\tgraphwar_setup_control\tGraphwarSetupControl\t"))
            .unwrap();
        let fields: Vec<_> = linux.split('\t').collect();
        let address = |i: usize| u64::from_str_radix(fields[i].strip_prefix("0x").unwrap(), 16).unwrap();
        assert_eq!(address(4), FN_SETUP_INHERENT_IMPL);
        assert_eq!(address(5), FN_SETUP_TRAIT_IMPL);
        assert_eq!(address(6), FN_SETUP_CALLBACK_WRITER);
        assert_eq!(address(10), FN_SETUP_REGISTER_CONSTANTS);
        assert_ne!(address(6), address(10));
        assert_eq!((address(11), address(12)), SETUP_CALLBACKS);
        assert_eq!((address(19), address(18)), INNER_INIT_V1_PTRS);
        assert_eq!((address(13), address(8)), INNER_INIT_V2_PTRS);
    }

    #[test]
    fn macro_generated_entries_keep_their_instruction_evidence() {
        assert_eq!(INNER_INIT_V1_PTRS, (0x40_d3a0, 0x41_5560));
        assert_eq!(INNER_INIT_V2_PTRS, (0x40_dac0, 0x40_e6c0));
        assert_eq!(SETUP_CALLBACKS, (0x4d_98d0, 0x4d_9820));
        assert_eq!(FN_REQUEST_LOCK_CHANGE, 0x51_7490);
        assert_eq!(LOCK_BUTTON_CLIENT_QUEUE_OFFSET, 0x1f8);
        assert_eq!(INNER_INIT_SEQUENCE.len(), 4);
    }
