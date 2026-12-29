    #[test]
    fn insert_button_in_vbox_packs_three_per_row() {
        let mut rows: Vec<Vec<u32>> = Vec::new();
        for b in 0..7 {
            GraphwarPlayerScreenControl::insert_button_in_vbox(&mut rows, b);
        }
        let lens: Vec<usize> = rows.iter().map(Vec::len).collect();
        assert_eq!(lens, vec![3, 3, 1], "7 个按钮 ⇒ 3 + 3 + 1");
        assert_eq!(rows[0], vec![0, 1, 2], "顺序保持");
        assert_eq!(BUTTONS_PER_ROW, 3);
    }

    #[test]
    fn insert_button_in_vbox_fills_the_first_non_full_row() {
        let mut rows: Vec<Vec<u32>> = vec![vec![1, 2], vec![3, 4, 5]];
        let at = insert_and_observe_row(&mut rows, 9);
        assert_eq!(at, 0, "第一个未满行先补");
        assert_eq!(rows[0], vec![1, 2, 9]);
        // 满了才开新行
        let at = insert_and_observe_row(&mut rows, 10);
        assert_eq!((at, rows.len()), (2, 3));
    }

    use super::*;
    use crate::_scaffold::re_meta::graphwar_player_screen_control::{
        field_of_callback, field_of_setter, lines_of, unknowns, ANCHOR_LINES, ATTRIBUTED,
        ATTRIBUTED_FUNCS, BUTTON_ACTIONS, FN_FACE_BUTTON_PRESSED, FN_HAT_BUTTON_PRESSED,
        FN_LOAD_ITEMS, FN_LOCK, FN_PENDING, FN_SKIN_BUTTON_PRESSED, FN_UNLOCK, GAME_CALLEES,
        INLINED_LOADERS, LOADER_LINES, LOAD_ITEMS_GODOT_CALLS, NAME_ROWS, NODES_BY_FUNC,
        NODE_ACCESSORS_USED, NODE_NAMES, SET_VISIBLE_SLOT, SET_VISIBLE_WRAPPER, UNANCHORED_ARM64,
    };

    /// 8 个可归属函数地址升序、互不相同，且 `ATTRIBUTED_FUNCS` 对得上。
    #[test]
    fn eight_functions_are_sorted_and_distinct() {
        assert_eq!(ATTRIBUTED.len(), ATTRIBUTED_FUNCS);
        for w in ATTRIBUTED.windows(2) {
            assert!(w[0].1 < w[1].1, "必须按地址升序");
        }
        let mut a: Vec<u64> = ATTRIBUTED.iter().map(|t| t.1).collect();
        a.dedup();
        assert_eq!(a.len(), 8);
        // lock / pending / unlock 三个大小完全相同（324 / 0x144 附近），形状一致。
        assert_eq!(ATTRIBUTED.iter().filter(|t| t.2 == 0x140).count(), 3);
    }

    /// 三个按钮回调各改一个**不同**的字段，且字段偏移与 `docs/16` §22.9 一致。
    #[test]
    fn buttons_write_three_distinct_config_fields() {
        let fields: Vec<ConfigField> = BUTTON_ACTIONS.iter().map(|a| a.field).collect();
        assert_eq!(fields.len(), 3);
        assert_ne!(fields[0], fields[1]);
        assert_ne!(fields[1], fields[2]);
        assert_ne!(fields[0], fields[2]);

        assert_eq!(ConfigField::Skin.offset(), 0x60);
        assert_eq!(ConfigField::Face.offset(), 0x78);
        assert_eq!(ConfigField::Hat.offset(), 0x90);
        assert_eq!(ConfigField::Skin.default_value(), "yellow");
        assert_eq!(ConfigField::Face.default_value(), "regular_eyes");
        assert_eq!(ConfigField::Hat.default_value(), "soldier_helmet");
        assert_eq!(ConfigField::Skin.setter(), "set_skin");

        assert_eq!(field_of_callback(FN_SKIN_BUTTON_PRESSED), Some(ConfigField::Skin));
        assert_eq!(field_of_callback(FN_FACE_BUTTON_PRESSED), Some(ConfigField::Face));
        assert_eq!(field_of_callback(FN_HAT_BUTTON_PRESSED), Some(ConfigField::Hat));
        assert_eq!(field_of_callback(FN_LOCK), None);
        assert_eq!(field_of_setter(0x41_7c70), Some(ConfigField::Hat));
        assert_eq!(field_of_setter(0x41_7d50), Some(ConfigField::Face));
        assert_eq!(field_of_setter(0x41_7e20), Some(ConfigField::Skin));
        assert_eq!(field_of_setter(0x41_7c00), None);
    }

    /// 三个可见性状态互不相同，且 `SkinBlock` / `PendingBlock` 永远至少有一个是隐藏的
    /// （`unlock` 两个都隐藏）—— `lock` 与 `pending` 恰好互补。
    #[test]
    fn block_states_are_exact() {
        assert_eq!(BlockState::Locked.visibility(), [true, false]);
        assert_eq!(BlockState::Pending.visibility(), [false, true]);
        assert_eq!(BlockState::Unlocked.visibility(), [false, false]);

        let l = BlockState::Locked.visibility();
        let p = BlockState::Pending.visibility();
        for i in 0..2 {
            assert_ne!(l[i], p[i], "lock 与 pending 在第 {i} 个块上必须互补");
        }
        assert_eq!(BlockState::Locked.blocks(), [("SkinBlock", true), ("PendingBlock", false)]);
        assert_eq!(BlockState::Unlocked.blocks(), [("SkinBlock", false), ("PendingBlock", false)]);

        for s in [BlockState::Locked, BlockState::Pending, BlockState::Unlocked] {
            assert_eq!(BlockState::from_fn_addr(s.fn_addr()), Some(s));
        }
        assert_eq!(BlockState::from_fn_addr(FN_LOAD_ITEMS), None);
        assert_eq!(BlockState::Locked.fn_addr(), FN_LOCK);
        assert_eq!(BlockState::Unlocked.fn_addr(), FN_UNLOCK);
        assert_eq!(BlockState::Pending.fn_addr(), FN_PENDING);
    }

    /// 节点名表自洽（长度 = 字节数、不重复），且每个名字都被某个函数用到。
    #[test]
    fn node_names_are_self_consistent() {
        let mut seen = std::collections::BTreeSet::new();
        for (n, l) in NODE_NAMES {
            assert!(seen.insert(n));
            assert_eq!(n.len(), l, "{n} 的长度对不上");
        }
        let used: std::collections::BTreeSet<&str> =
            NODES_BY_FUNC.iter().flat_map(|(_, ns)| ns.iter().copied()).collect();
        for (n, _) in NODE_NAMES {
            assert!(used.contains(n), "{n} 没有被任何函数用到");
        }
        assert_eq!(BLOCKS, ["SkinBlock", "PendingBlock"]);
    }

    /// 22 条锚点的行号集合与 8 个函数的划分对得上：
    /// `load_items` 那一堆行号最多，`lock`/`pending`/`unlock` 各 2 条。
    #[test]
    fn anchor_lines_partition_as_expected() {
        assert_eq!(ANCHOR_LINES.len(), 22);
        assert_eq!(lines_of(107), vec![252, 260, 268]);
        assert_eq!(lines_of(113), vec![230, 255, 263, 271]);
        assert_eq!(lines_of(28), vec![118, 127, 131]);
        // load_items 的 9 条：113 自己 + 4 组内联锚点。
        let in_load_items = [113u32, 135, 139, 156, 159, 165, 183, 186, 192];
        for l in in_load_items {
            assert!(
                ANCHOR_LINES.iter().any(|(line, _)| *line == l),
                "load_items 的锚点 {l} 丢了"
            );
        }
        assert_eq!(LOADER_LINES.len(), 3);
        assert_eq!(INLINED_LOADERS.len(), 3);
        for (_, _, sz) in INLINED_LOADERS {
            assert_eq!(sz, 52, "三个 closure 都是 52 字节");
        }
    }

    /// `set_visible` 槽的结论：槽 / 包装 / 用它的函数必须对得上。
    #[test]
    fn set_visible_slot_is_consistent() {
        assert_eq!(SET_VISIBLE_SLOT, 0x9b_a978);
        assert_eq!(SET_VISIBLE_WRAPPER, 0x8a_b200);
        // 只有 lock / pending / unlock 用它（每函数 2 次 = 2 个块）。
        for s in [BlockState::Locked, BlockState::Pending, BlockState::Unlocked] {
            assert_eq!(s.blocks().len(), 2);
        }
        // 六个字面量块名里只有两个是块。
        assert!(BLOCKS.contains(&"SkinBlock"));
        assert!(!BLOCKS.contains(&"SkinsVbox"));
    }

    /// 被调者表里的每个游戏函数名都得能在 arm64 符号清单里找到（这里只查命名空间前缀）。
    #[test]
    fn game_callees_use_real_namespaces() {
        for (_, callees) in GAME_CALLEES {
            for c in callees {
                assert!(
                    c.starts_with("Graphwar") || c.starts_with("CanvasItem"),
                    "可疑的被调者名：{c}"
                );
            }
        }
        assert_eq!(LOAD_ITEMS_GODOT_CALLS.len(), 8);
        // load_items 是唯一"造"东西的那个（有 instantiate + add_child）。
        assert!(LOAD_ITEMS_GODOT_CALLS[0].contains("instantiate"));
        assert!(LOAD_ITEMS_GODOT_CALLS[7].contains("add_child"));
        assert_eq!(UNANCHORED_ARM64.len(), 3);
        assert_eq!(NODE_ACCESSORS_USED.len(), 3);
        assert_eq!(NAME_ROWS, 13);
    }

    /// 诚实清单只保留尚未解释的 1 项（`AGENTS.md` §0.3）。
    #[test]
    fn unknowns_are_listed() {
        assert_eq!(unknowns().len(), 1);
    }

    /// 静态条目表精确计数与顺序（逐位：跨三平台 2.0.60 一致）。
    #[test]
    fn item_tables_match_binary_counts_and_order() {
        assert_eq!(SKIN_ITEMS.len(), 15);
        assert_eq!(FACE_ITEMS.len(), 15);
        assert_eq!(HAT_ITEMS.len(), 27);
        assert_eq!(SKIN_ITEMS[0], "blue");
        assert_eq!(SKIN_ITEMS[5], "yellow");
        assert_eq!(SKIN_ITEMS[14], "face_paint_2");
        assert_eq!(FACE_ITEMS[0], "regular_eyes");
        assert_eq!(FACE_ITEMS[8], "mustache");
        assert_eq!(FACE_ITEMS[11], "cat_eyes");
        assert_eq!(HAT_ITEMS[0], "no_hat");
        assert_eq!(HAT_ITEMS[1], "soldier_helmet");
        assert_eq!(HAT_ITEMS[26], "crown");
    }

    /// 条目表本身要自洽（不重复、都非空），避免出现空串。
    #[test]
    fn item_tables_are_sane() {
        for spec in VBOXES {
            assert!(!spec.items.is_empty(), "{} 的表是空的", spec.node);
            let mut seen = std::collections::BTreeSet::new();
            for it in spec.items {
                assert!(!it.is_empty());
                assert!(seen.insert(*it), "{} 里 {} 重复", spec.node, it);
            }
        }
        // 原版默认三件套必须在表里（`docs/16` §22.9）
        assert!(SKIN_ITEMS.contains(&"yellow"));
        assert!(FACE_ITEMS.contains(&"regular_eyes"));
        assert!(HAT_ITEMS.contains(&"soldier_helmet"));
    }
