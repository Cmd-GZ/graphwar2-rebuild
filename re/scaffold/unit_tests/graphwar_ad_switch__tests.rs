    use super::*;
    use crate::_scaffold::graphwar_ad_switch_model::AdSwitch;
    use crate::_scaffold::re_meta::graphwar_ad_switch::{
        export, function_at, ghidra, AD_UNIT_ID_LEN, AD_UNIT_ID_LITERAL, AD_VIEW_CHAIN,
        ANCHOR_LINES, CLASS_LEN, CLASS_LITERAL, EXPORTS, FUNCTIONS, MODULE_HAS_NO_OWNED_WRITER,
        OWNED_WRITERS, SOURCE_FILE,
    };

    #[test]
    fn six_functions_match_the_arm64_count() {
        assert_eq!(FUNCTIONS.len(), 6);
        // docs/19 §3.0.3：「全二进制只有 6 条 FUNC 符号」——x86 侧同样是 6
        let mut addrs: Vec<u64> = FUNCTIONS.iter().map(|f| f.vaddr).collect();
        addrs.sort_unstable();
        assert_eq!(
            addrs,
            vec![0x4e51_00, 0x4e52_80, 0x4e97_30, 0x4e98_e0, 0x4e9a_f0, 0x4e9c_90]
        );
        assert!(function_at(0x4e51_00).is_some());
        assert!(function_at(0x4e51_01).is_none());
        for f in FUNCTIONS.iter() {
            assert_eq!(ghidra(f.vaddr), f.vaddr + 0x10_0000);
        }
    }

    #[test]
    fn spans_are_the_same_multiset_as_the_function_input_drivers() {
        // 两组 gdext 单态化被两个类各实例化一次：跨度多重集相同
        let mut here: Vec<u32> = FUNCTIONS.iter().map(|f| f.span).collect();
        here.sort_unstable();
        let mut there: Vec<u32> = crate::_scaffold::re_meta::graphwar_function_input::FUNCTIONS[..6]
            .iter()
            .map(|f| f.span)
            .collect();
        there.sort_unstable();
        assert_eq!(here, there);
    }

    #[test]
    fn anchors_are_exactly_three_lines() {
        assert_eq!(ANCHOR_LINES, [(7, 10), (14, 1), (45, 1)]);
        let mut seen: Vec<(u32, u32)> = FUNCTIONS.iter().filter_map(|f| f.anchor).collect();
        seen.sort_unstable();
        seen.dedup();
        for a in seen.iter() {
            assert!(ANCHOR_LINES.contains(a), "{a:?}");
        }
        // 45 行 ⇒ 原版这个文件很短（docs/02 §18 A 表：7–45）
        assert!(ANCHOR_LINES.iter().all(|(l, _)| *l <= 45));
    }

    #[test]
    fn two_exports_with_documented_lengths() {
        let names: Vec<&str> = EXPORTS.iter().map(|e| e.name).collect();
        assert_eq!(names, vec!["are_ads_enabled", "get_ad_unit_id"]);
        for e in EXPORTS.iter() {
            assert_eq!(e.name.len() as u32, e.name_len, "{}", e.name);
            assert!(export(e.name).is_some());
        }
        assert!(export("set_owned").is_none());
    }

    #[test]
    fn ad_unit_id_is_the_google_test_id_and_38_bytes() {
        assert_eq!(AD_UNIT_ID.len(), 38);
        assert_eq!(AD_UNIT_ID.len() as u32, AD_UNIT_ID_LEN);
        assert!(AD_UNIT_ID.starts_with("ca-app-pub-3940256099942544/"));
        assert_eq!(AdSwitch::new().get_ad_unit_id(), unit_id());
    }

    #[test]
    fn enabled_depends_on_build_and_owned() {
        #[cfg(any(target_os = "linux", target_os = "macos", target_os = "windows"))]
        assert!(!ads_enabled_from_owned(false));
        #[cfg(target_os = "android")]
        assert!(ads_enabled_from_owned(false));
        assert!(!ads_enabled_from_owned(true));
        // 初值 true（arm64 create 写 1）⇒ 首次启动「广告关闭」
        assert_eq!(DEFAULT_OWNED, true);
        let s = AdSwitch::new();
        assert_eq!(s.owned(), true);
        assert_eq!(s.are_ads_enabled(), false);
        assert_eq!(AdSwitch::with_owned(false).are_ads_enabled(), ads_enabled_from_owned(false));
        assert_eq!(AdSwitch::default(), AdSwitch::new());
    }

    #[test]
    fn only_the_root_node_writes_owned() {
        assert_eq!(OWNED_WRITERS.len(), 2);
        assert!(MODULE_HAS_NO_OWNED_WRITER);
        for (who, _v, _addr) in OWNED_WRITERS.iter() {
            assert!(who.starts_with("GraphwarRootNode::"));
        }
        // 写者的效果与 AdSwitch 的两个方法一致
        let mut s = AdSwitch::new();
        s.purchase_denied();
        assert_eq!(s.owned(), OWNED_WRITERS[1].1);
        assert_eq!(s.are_ads_enabled(), ads_enabled_from_owned(false));
        s.purchase_confirmed();
        assert_eq!(s.owned(), OWNED_WRITERS[0].1);
        assert_eq!(s.are_ads_enabled(), false);
    }

    #[test]
    fn field_offset_and_class_literals() {
        assert_eq!(OWNED_FIELD_OFFSET, 0x18);
        assert_eq!(CLASS, "GraphwarAdSwitch");
        assert_eq!(CLASS.len() as u32, CLASS_LEN);
        assert_eq!(CLASS_LEN, 16); // 0x10，指令立即数
        assert_eq!(SOURCE_FILE, "src/graphwar_ad_switch.rs");
        assert_eq!(CLASS_LITERAL, 0x19e6_a0);
        assert_eq!(AD_UNIT_ID_LITERAL, 0x1c43_ff);
    }

    #[test]
    fn ad_view_chain_lives_outside_this_module() {
        assert_eq!(AD_VIEW_CHAIN.0, "create_ad_view");
        assert_eq!(AD_VIEW_CHAIN.1, "destroy_ad_view");
        assert_eq!(ghidra(AD_VIEW_CHAIN.2), 0x4af_850);
    }
