    use super::*;
    use crate::_scaffold::re_meta::graphwar_lan_vbox::{
        function_at, function_named, ghidra, Link, BASE_CLASS, BASE_OFFSET, CLASS,
        CLIENT_DIFF_COUNT, CONSUMED_FIELDS, DEFAULT_SHOW_GLOBAL, FUNCTIONS, INSTANCE_SIZE,
        JOIN_BUTTON_X86_REFS, LAN_BUCKET_BYTES, MODE_BUTTON_ANCHOR_PAIRS, ORDER_IS_HASH_ORDER,
        PLAYER_COUNT_PAD, PROCESS_ANCHORS, PROCESS_ARM64_SIZE, PROCESS_X86, PROCESS_X86_SPAN,
        RECEIVER_OFFSET, ROOT_MODULE_CONTAINER_OFFSET, ROOT_TEXTURE_LOADER_OFFSET, ROWS_OFFSET,
        ROW_BUCKET_BYTES, ROW_FIELD_ANCHOR_LINES, ROW_SCENE_LEN, ROW_SCENE_X86_REFS, SENDER_OFFSET,
        SHOW_GLOBAL_OFFSET, SOURCE_FILE, SOURCE_LAST_ANCHOR_LINE, UNKNOWNS,
    };
    use std::net::{Ipv4Addr, SocketAddrV4};

    fn addr(last: u8) -> SocketAddr {
        SocketAddr::V4(SocketAddrV4::new(Ipv4Addr::new(127, 0, 0, last), 35245))
    }

    fn entry(name: &str, players: u32, locked: bool) -> RoomEntry {
        RoomEntry {
            room_name: name.to_string(),
            player_count: players,
            locked,
            axis_mode: "EveryUnit",
            function_mode: "NormalFunction",
            turn_mode: "SequentialTurns",
            time_mode: "Timer1m",
        }
    }

    #[test]
    fn thirteen_functions_and_ambiguous_ones_stay_unnamed() {
        assert_eq!(FUNCTIONS.len(), 13);
        let unique: Vec<&str> = FUNCTIONS
            .iter()
            .filter(|f| f.link == Link::UniqueAnchor)
            .map(|f| f.name)
            .collect();
        assert_eq!(unique.len(), 3, "{unique:?}");
        assert!(unique.iter().any(|n| n.contains("process")));
        let p = function_named("<GraphwarLanVBox as IVBoxContainer>::process").unwrap();
        assert_eq!(p.x86, Some(PROCESS_X86));
        assert_eq!(ghidra(PROCESS_X86), 0x5f90_b0);
        // 歧义项一个都不许被写成确定值
        for f in FUNCTIONS.iter().filter(|f| f.link == Link::Ambiguous) {
            assert_eq!(f.x86, None, "{} 不许挑候选", f.name);
        }
        for f in FUNCTIONS.iter().filter(|f| f.link == Link::Unknown) {
            assert_eq!(f.x86, None);
            assert_eq!(f.anchor, None);
        }
        let join = function_at(0x4491_24).unwrap();
        assert_eq!(join.link, Link::Observed);
        assert_eq!(join.x86, Some(0x4f01_c0));
        let mut mapped: Vec<_> = FUNCTIONS.iter().filter_map(|f| f.x86).collect();
        mapped.sort_unstable();
        assert_eq!(mapped, [0x4e8f_80, 0x4e93_80, 0x4f01_c0, 0x4f8e_80, PROCESS_X86]);
        let init = function_at(0x450a_90).unwrap();
        assert_eq!(init.link, Link::Observed);
        assert_eq!(init.x86, Some(0x4f8e_80));
    }

    #[test]
    fn process_size_is_an_upper_bound_not_a_fingerprint() {
        assert_eq!(function_at(0x450c_20).unwrap().size, PROCESS_ARM64_SIZE);
        assert!(PROCESS_X86_SPAN >= PROCESS_ARM64_SIZE, "跨度是上界");
        // docs/02 §19：这一版函数被整体重排，大小比只能当上界，不能当判据
        let ratio = f64::from(PROCESS_X86_SPAN) / f64::from(PROCESS_ARM64_SIZE);
        assert!(ratio > 1.0 && ratio < 1.2, "ratio={ratio}");
    }

    #[test]
    fn anchors_match_the_four_mode_button_shape() {
        assert_eq!(PROCESS_ANCHORS.len(), 15);
        for (a, b) in MODE_BUTTON_ANCHOR_PAIRS.iter() {
            assert!(
                PROCESS_ANCHORS.contains(&(*a, 135)) || PROCESS_ANCHORS.contains(&(*a, 143)),
                "{a}"
            );
            assert!(PROCESS_ANCHORS.iter().any(|(l, _)| l == b));
            assert_eq!(*b, a + 1, "每个模式按钮占两行");
        }
        for line in ROW_FIELD_ANCHOR_LINES.iter() {
            assert!(PROCESS_ANCHORS.iter().any(|(l, _)| l == line), "{line}");
        }
        assert!(PROCESS_ANCHORS
            .iter()
            .all(|(l, _)| *l <= SOURCE_LAST_ANCHOR_LINE));
        // docs/02 §18 A 表的 28–135 是 2024 版的数；2.0.60 至少到 174 行
        assert!(SOURCE_LAST_ANCHOR_LINE > 135);
    }

    #[test]
    fn instance_layout_is_the_seventy_byte_shape() {
        assert_eq!(SENDER_OFFSET, 0x00);
        assert_eq!(RECEIVER_OFFSET, 0x10);
        assert_eq!(BASE_OFFSET, 0x20);
        assert_eq!(ROWS_OFFSET, 0x38);
        assert_eq!(SHOW_GLOBAL_OFFSET, 0x68);
        assert_eq!(INSTANCE_SIZE, 0x70);
        assert!(SENDER_OFFSET + 16 <= RECEIVER_OFFSET);
        assert!(RECEIVER_OFFSET + 16 <= BASE_OFFSET);
        assert!(BASE_OFFSET + 24 <= ROWS_OFFSET);
        assert!(ROWS_OFFSET + 48 <= SHOW_GLOBAL_OFFSET);
        assert!(SHOW_GLOBAL_OFFSET + 1 <= INSTANCE_SIZE);
        assert_eq!(DEFAULT_SHOW_GLOBAL, false, "默认 Local 页");
        assert_eq!(ROW_BUCKET_BYTES, 32 + 16, "SocketAddr + Gd");
    }

    #[test]
    fn source_selection_is_the_show_global_flag() {
        assert_eq!(Source::from_show_global(false), Source::Lan);
        assert_eq!(Source::from_show_global(true), Source::Broker);
        assert_eq!(Source::Lan.slot_offset(), 0x128);
        assert_eq!(Source::Broker.slot_offset(), 0x240);
        assert_eq!(Source::Lan.table_offset(), 0x1a0);
        assert_eq!(Source::Broker.table_offset(), 0x248);
        assert!(Source::Lan.table_offset() > Source::Lan.slot_offset());
        assert!(Source::Broker.table_offset() > Source::Broker.slot_offset());
        assert_ne!(Source::Lan.slot_offset(), Source::Broker.slot_offset());
        assert_eq!(LAN_BUCKET_BYTES, 120, "docs/144 §1.1 的 0x78");
        assert_eq!(ROOT_MODULE_CONTAINER_OFFSET, 0x1668);
        assert_eq!(ROOT_TEXTURE_LOADER_OFFSET, 0x16a0);
    }

    #[test]
    fn player_count_text_is_padded_with_two_spaces() {
        let e = entry("US Room 1", 0, false);
        assert_eq!(e.player_count_text(), "  0  ");
        assert_eq!(e.player_count_text().len(), 1 + 2 * PLAYER_COUNT_PAD);
        assert_eq!(entry("x", 12, false).player_count_text(), "  12  ");
        assert_eq!(e.player_count_text().trim(), "0");
        assert_eq!(PLAYER_COUNT_PAD, 2);
    }

    #[test]
    fn join_is_disabled_exactly_for_locked_rooms() {
        assert!(entry("a", 1, false).join_enabled());
        assert!(!entry("b", 1, true).join_enabled());
        assert_eq!(CONSUMED_FIELDS, 7);
        let e = entry("mode", 3, false);
        assert_eq!(
            e.mode_keys(),
            ["EveryUnit", "NormalFunction", "SequentialTurns", "Timer1m"]
        );
    }

    #[test]
    fn frame_plan_keeps_source_order_and_never_sorts() {
        let existing: HashMap<SocketAddr, u64> =
            [(addr(3), 1u64), (addr(1), 2u64)].into_iter().collect();
        // 故意传一个"倒"的源顺序：计划必须原样保留
        let source = vec![addr(9), addr(3), addr(1)];
        let plan = plan_frame(source.iter(), &existing);
        assert_eq!(plan.order, source, "顺序原样保留（无排序）");
        assert_eq!(
            plan.actions,
            vec![RowAction::Create, RowAction::Refresh, RowAction::Refresh]
        );
        assert!(plan.stale.is_empty());

        // 源表少一条 ⇒ 那一条进 stale，其余顺序不变
        let plan = plan_frame(vec![addr(1)].iter(), &existing);
        assert_eq!(plan.order, vec![addr(1)]);
        assert_eq!(plan.stale, vec![addr(3)]);
        assert!(ORDER_IS_HASH_ORDER);
    }

    #[test]
    fn model_creates_reuses_and_frees_rows() {
        let mut vb = LanVBox::new();
        assert_eq!(vb.row_count(), 0);
        assert_eq!(vb.show_global(), false);
        assert_eq!(vb.source(), Source::Lan);

        let a = addr(1);
        let b = addr(2);
        let plan = vb.sync_rows(&[a, b]);
        assert_eq!(plan.actions, vec![RowAction::Create, RowAction::Create]);
        assert_eq!(vb.row_count(), 2);

        // 同一帧再来一次：行被复用，id 不变
        let first_id = vb.row_of(&a).unwrap();
        let plan = vb.sync_rows(&[a, b]);
        assert_eq!(plan.actions, vec![RowAction::Refresh, RowAction::Refresh]);
        assert_eq!(vb.row_of(&a), Some(first_id), "复用同一个行节点");

        // b 从源表消失 ⇒ 被清掉，a 留着
        let plan = vb.sync_rows(&[a]);
        assert_eq!(plan.stale, vec![b]);
        assert_eq!(vb.row_count(), 1);
        assert_eq!(vb.row_of(&b), None);

        // Global 页换源（同一个行缓存；原版也是同一个 HashMap）
        vb.set_show_global(true);
        assert_eq!(vb.source(), Source::Broker);
        assert_eq!(vb.sync_rows(&[a]).actions, vec![RowAction::Refresh]);
    }

    #[test]
    fn invisible_vbox_does_nothing() {
        let mut vb = LanVBox::new();
        vb.set_visible(false);
        assert_eq!(vb.visible(), false);
        let plan = vb.sync_rows(&[addr(1), addr(2)]);
        assert!(plan.order.is_empty());
        assert!(plan.stale.is_empty());
        assert_eq!(vb.row_count(), 0, "不可见 ⇒ 一行都不建（0x450ddc 的 tbz）");
        vb.set_visible(true);
        assert_eq!(vb.sync_rows(&[addr(1)]).actions, vec![RowAction::Create]);
        assert_eq!(vb.row_count(), 1);
    }

    #[test]
    fn join_goes_through_the_channel_and_lands_next_frame() {
        let mut vb = LanVBox::new();
        let a = addr(7);
        vb.press_join(a);
        // 按下不等于立刻连：请求还在通道里
        assert_eq!(vb.pending_join_requests(), 1);
        assert_eq!(vb.row_count(), 0);
        // 下一帧 ① 步才排空
        assert_eq!(vb.drain_join_requests(), vec![a]);
        assert_eq!(vb.pending_join_requests(), 0);
        assert!(vb.drain_join_requests().is_empty());
        // 连点两次就是两条（通道不去重 —— 原版也没有）
        vb.press_join(a);
        vb.press_join(a);
        assert_eq!(vb.drain_join_requests(), vec![a, a]);
    }

    #[test]
    fn literals_and_names_are_the_observed_bytes() {
        assert_eq!(CLASS, "GraphwarLanVBox");
        assert_eq!(BASE_CLASS, "VBoxContainer");
        assert_eq!(SOURCE_FILE, "src/graphwar_lan_vbox.rs");
        assert_eq!(ROW_SCENE, "res://game_room_entry.tscn");
        assert_eq!(ROW_SCENE.len() as u32, ROW_SCENE_LEN);
        assert_eq!(ROOT_NODE_NAME, "GraphwarRootNode");
        assert_eq!(ROOT_NODE_NAME.len(), 16, "指令里的长度 0x10");
        for (name, len) in ROW_NODE_NAMES.iter() {
            assert_eq!(name.len() as u32, *len, "{name} 的长度和指令立即数不符");
        }
        assert_eq!(ROW_NODE_NAMES.len(), CONSUMED_FIELDS);
        let mut names: Vec<&str> = ROW_NODE_NAMES.iter().map(|(n, _)| *n).collect();
        names.sort_unstable();
        names.dedup();
        assert_eq!(names.len(), 7);
        // x86 侧的字面量引用必须都落在 process 里（独立于"函数大小"的第二条证据）
        for a in ROW_SCENE_X86_REFS.iter() {
            assert!(
                *a >= PROCESS_X86 && *a < PROCESS_X86 + u64::from(PROCESS_X86_SPAN),
                "{a:#x} 不在 process 里"
            );
        }
        for a in JOIN_BUTTON_X86_REFS.iter() {
            assert!(
                *a >= PROCESS_X86 && *a < PROCESS_X86 + u64::from(PROCESS_X86_SPAN),
                "{a:#x} 不在 process 里"
            );
        }
        // 两条分支各一条 load，所以正好 2 条
        assert_eq!(ROW_SCENE_X86_REFS.len(), 2);
        // 每分支 JoinButton 两处（挂处理器 + 设图标/禁用）
        assert_eq!(JOIN_BUTTON_X86_REFS.len(), 4);
    }

    #[test]
    fn unknowns_are_registered_not_guessed() {
        assert_eq!(UNKNOWNS.len(), 2);
        assert_eq!(CLIENT_DIFF_COUNT, 6);
        for u in UNKNOWNS.iter() {
            assert!(!u.is_empty());
        }
        assert!(UNKNOWNS.iter().any(|u| u.contains("未知")));
        assert!(UNKNOWNS.iter().any(|u| u.contains("未定")));
    }
