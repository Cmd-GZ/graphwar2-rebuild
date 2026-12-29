    use super::*;
    use crate::_scaffold::function_probe::{active_window_ticks, FunctionTable};
    use std::mem::{offset_of, size_of};

    #[test]
    fn poisoned_function_data_reports_the_lock_error() {
        use std::panic::{catch_unwind, AssertUnwindSafe};

        let mut manager = GraphwarFunctionManager::skeleton();
        let data = manager.get_data();
        let cause = catch_unwind(|| {
            let _guard = data.lock().unwrap();
            panic!("poison the function table");
        });
        assert!(cause.is_err() && data.is_poisoned());

        let operations: [fn(&mut GraphwarFunctionManager); 6] = [
            |m| drop(m.get_function(9)),
            |m| drop(m.get_function_text(9)),
            |m| m.set_function_active_tick(9, None),
            |m| m.set_function_points(9, None),
            |m| drop(m.get_active_functions_on_tick(100)),
            |m| drop(m.get_active_functions_on_tick_no_fade(100)),
        ];
        for operation in operations {
            let error = catch_unwind(AssertUnwindSafe(|| operation(&mut manager))).unwrap_err();
            let message = error.downcast_ref::<String>().unwrap();
            assert!(
                message.starts_with("called `Result::unwrap()` on an `Err` value: PoisonError"),
                "{message}"
            );
        }
    }

    #[test]
    #[should_panic(expected = "called `Option::unwrap()` on a `None` value")]
    fn set_function_requires_a_bound_tick_handler() {
        GraphwarFunctionManager::skeleton().set_function(9, "x", None);
    }

    /// 4 个字段偏移 + 总尺寸 == 原版（`观测`，三份构建逐偏移一致，见文件头表格）。
    #[test]
    fn layout_matches_the_original_32_bytes() {
        assert_eq!(size_of::<GraphwarFunctionManager>(), 32, "原版 32 字节");
        assert_eq!(offset_of!(GraphwarFunctionManager, self_weak), 0x00);
        assert_eq!(offset_of!(GraphwarFunctionManager, event_queue), 0x08);
        assert_eq!(offset_of!(GraphwarFunctionManager, container), 0x10);
        assert_eq!(offset_of!(GraphwarFunctionManager, data), 0x18);
        for f in [
            size_of::<Weak<RefCell<GraphwarFunctionManager>>>(),
            size_of::<Rc<RefCell<GraphwarEventQueue>>>(),
            size_of::<Weak<RefCell<GraphwarModuleContainer>>>(),
            size_of::<Arc<Mutex<GraphwarFunctionData>>>(),
        ] {
            assert_eq!(f, 8, "4 个字段都是单指针");
        }
    }

    /// 内层 48 字节 = 一张 `HashMap<u32, FunctionState>`（`观测`）。
    #[test]
    fn inner_data_is_one_hashmap_of_48_bytes() {
        assert_eq!(size_of::<GraphwarFunctionData>(), 48);
        assert_eq!(offset_of!(GraphwarFunctionData, functions), 0);
        assert_eq!(size_of::<HashMap<u32, FunctionState>>(), 48);
        assert_eq!(FunctionState::SIZE, 112);
        assert_eq!(offset_of!(FunctionState, function), 0x00);
        assert_eq!(offset_of!(FunctionState, function_text), 0x18);
        assert_eq!(offset_of!(FunctionState, corrected_function_text), 0x30);
        assert_eq!(offset_of!(FunctionState, points), 0x48);
        assert_eq!(offset_of!(FunctionState, update_tick), 0x60);
        assert_eq!(offset_of!(FunctionState, active_tick), 0x68);
        assert_eq!(std::mem::size_of::<(u32, FunctionState)>(), 0x78);
    }

    /// 空壳实例的四个字段都是"空"值（不 panic、可取回）。
    #[test]
    fn skeleton_has_the_four_empty_fields() {
        let m = GraphwarFunctionManager::skeleton();
        assert!(m.self_weak.strong_count() == 0);
        assert!(m.container.strong_count() == 0);
        assert!(!m.data_mutex_ptr().is_null());
        assert_eq!(m.event_queue.borrow().len(), 0);
        assert_eq!(GraphwarFunctionManager::SIZE, 32);
    }

    // ── §六：活跃窗口 / 淡出（T88；期望值全部来自反汇编，不来自本实现）──────────────

    /// `get_active_functions_on_tick`（`0x3be5e6`–`0x3be613`）：
    /// `tick > active_tick` **严格**，且 `30·d < len + 1800`。
    #[test]
    fn active_window_is_strict_and_has_an_1800_point_tail() {
        // 严格大于：tick == active_tick 不在场（0x3be5fb 的 `jbe`）
        assert!(!is_active_on_tick(615, 615, 780));
        assert!(is_active_on_tick(616, 615, 780));

        // 0 点（还没注入）⇒ 尾巴 1800/30 = 60 tick：d=59 ⇒ 30·59 = 1770 < 1800 还在场
        assert!(is_active_on_tick(59, 0, 0), "d=59 ⇒ 1770 < 1800");
        assert!(!is_active_on_tick(60, 0, 0), "d=60 ⇒ 1800 不 < 1800");
        assert_eq!(active_window_ticks(0), 59);

        // 780 点 = 26 tick 揭示完 ⇒ d ≤ 85（30·85 = 2550 < 2580）
        assert_eq!(active_window_ticks(780), 85);
        assert!(is_active_on_tick(615 + 85, 615, 780), "d=85 ⇒ 2550 < 2580 ⇒ 还在场");
        assert!(!is_active_on_tick(615 + 86, 615, 780), "d=86 ⇒ 30·86 = 2580 = 780+1800 ⇒ 不在场");
    }

    /// `get_active_functions_on_tick_no_fade`（`0x3bf620`）：末项 `30·d < len`，**没有**尾巴。
    #[test]
    fn no_fade_variant_stops_as_soon_as_reveal_completes() {
        assert!(is_active_on_tick_no_fade(615 + 25, 615, 780), "d=25: 750 < 780 还在揭示");
        assert!(!is_active_on_tick_no_fade(615 + 26, 615, 780), "d=26: 780 不 < 780 ⇒ 揭完");
        assert!(!is_active_on_tick_no_fade(615, 615, 780), "tick == active_tick 不成立");
    }

    /// `get_function_fade_on_tick`（`0x455a40`）：未在场 / 还在揭示 ⇒ **1.0**；
    /// 之后 `max(0, 1 − (d − len/30)/60)`。
    #[test]
    fn fade_is_one_until_reveal_ends_then_linear_over_60_ticks() {
        // len = 780 ⇒ len/30 = 26（magic 除法，无符号）
        assert_eq!(function_fade_on_tick(615, 615, 780), 1.0, "d=0 ⇒ 1.0（0x455b0d 的 jbe）");
        assert_eq!(function_fade_on_tick(614, 615, 780), 1.0, "tick < active ⇒ 1.0（无符号下溢支）");
        assert_eq!(function_fade_on_tick(615 + 26, 615, 780), 1.0, "d == len/30 ⇒ 1.0（0x455b24）");
        // d = 27 ⇒ d2 = 1 ⇒ 1 − 1/60
        assert!((function_fade_on_tick(615 + 27, 615, 780) - (1.0 - 1.0 / 60.0)).abs() < 1e-12);
        // d = 86 ⇒ d2 = 60 ⇒ 恰好 0.0
        assert_eq!(function_fade_on_tick(615 + 86, 615, 780), 0.0);
        // 再往后被 max(…, 0.0) 夹住（0x455b42 的 `maxsd`）
        assert_eq!(function_fade_on_tick(615 + 200, 615, 780), 0.0);
        // len = 0 ⇒ len/30 = 0 ⇒ d=1 就开始淡出（第 1 tick 后 alpha = 1−1/60）
        assert!((function_fade_on_tick(1, 0, 0) - (1.0 - 1.0 / 60.0)).abs() < 1e-12);
        // 0x455a4c：HashMap 空/没这一格 ⇒ 1.0（本层由 `get_function_fade_on_tick` 兜）
        let f = FunctionTable::new();
        assert_eq!(f.get_function_fade_on_tick(7, 1000), 1.0, "没这一格 ⇒ 1.0");
    }

    /// `FunctionTable` 的三张表接线：`active_tick` + `points_len` 一起决定窗口，
    /// 淡出走同一份算式（这张表是**我方形状**，原版状态在 `FunctionState` 里）。
    #[test]
    fn table_window_uses_the_reported_point_count() {
        let mut f = FunctionTable::new();
        f.set_function_active_tick(230, 615);
        // 没报长度 ⇒ 尾巴 1800/30 = 60 tick（d ≤ 59）
        assert!(f.get_active_functions_on_tick(616).contains(&230));
        assert!(f.get_active_functions_on_tick(674).contains(&230), "d=59 ⇒ 1770 < 1800 ⇒ 还在场");
        assert!(f.get_active_functions_on_tick(675).is_empty(), "d=60 ⇒ 1800 不 < 1800 ⇒ 出窗口");

        // 报 780 点 ⇒ d ≤ 85
        f.set_function_points_len(230, 780);
        assert!(f.get_active_functions_on_tick(615 + 85).contains(&230));
        assert!(f.get_active_functions_on_tick(615 + 86).is_empty());
        // no_fade：揭完即退（26 tick）
        assert!(f.get_active_functions_on_tick_no_fade(615 + 25).contains(&230));
        assert!(f.get_active_functions_on_tick_no_fade(615 + 26).is_empty());
        // 淡出在表上也能读
        assert_eq!(f.get_function_fade_on_tick(230, 641), 1.0, "d=26 = len/30 ⇒ 1.0");
        assert!((f.get_function_fade_on_tick(230, 642) - (1.0 - 1.0 / 60.0)).abs() < 1e-12);
        f.take_outbox();
    }
