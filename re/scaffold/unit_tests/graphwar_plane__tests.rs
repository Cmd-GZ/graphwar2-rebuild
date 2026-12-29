    use super::*;
    use crate::_scaffold::graphwar_plane_model::{
        is_partial_update_tag, obstacle_partial_update_event, obstacle_rect, PixelRect, PlaneIntent,
        ENTITY_TAG_A,
    };
    use crate::_scaffold::re_meta::graphwar_plane::{
        DRAW_LINE_CALLS_IN_PLANE, DRAW_LINE_SLOT, DRAW_RECT_SLOT, DRAW_SET_TRANSFORM_SLOT,
        ON_RESIZED_CHILD_OFFSETS, ON_RESIZED_ENGINE_SLOTS, PLANE_FUNCS, PLANE_GDEXT_ENTRIES,
        PLANE_TAIL_CHAIN, READY_EVENTS,
    };

    #[test]
    fn update_entities_marks_the_bound_entity_drawer() {
        let mut plane = PlaneIntent::new();
        assert_eq!(plane.update_entities(), None, "没绑定绘制器 ⇒ 无处可置脏");
        plane.entity_drawer = Some(42);
        assert_eq!(plane.update_entities(), Some(42));
        assert_eq!(plane.entity_update_requests, 2);
    }

    #[test]
    fn transform_matches_the_observed_formula() {
        assert_eq!(to_pixel(0.0, 0.0), (500, 300));
        assert_eq!(to_pixel(1.0, 1.0), (520, 320));
        assert_eq!(to_pixel(25.0, 15.0), (1000, 600));
        assert_eq!(to_pixel(-25.0, -15.0), (0, 0));
        // 向零截断（不是 floor）：-0.05*20+500 = 499.0
        assert_eq!(to_pixel(-0.05, 0.0), (499, 300));
    }

    #[test]
    fn rect_is_center_plus_minus_radius() {
        let r = obstacle_rect(0.0, 0.0, 1.0); // 半径 = 20 px
        let want = PixelRect { min_x: 480, min_y: 280, max_x: 520, max_y: 320 };
        assert_eq!(r, want);
        assert_eq!(r.width(), 40);
        assert_eq!(r.height(), 40);
    }

    #[test]
    fn only_two_tags_are_accepted() {
        assert!(is_partial_update_tag(0x28));
        assert!(is_partial_update_tag(0x29));
        assert!(!is_partial_update_tag(0x27));
        assert!(!is_partial_update_tag(0x2a));
    }

    #[test]
    #[should_panic]
    fn wrong_tag_panics_like_the_binary() {
        let mut v = Vec::new();
        obstacle_partial_update_event(&mut v, 0x27, 0.0, 0.0, 1.0);
    }

    fn span_of(addr: u64) -> u64 {
        PLANE_FUNCS
            .iter()
            .chain(PLANE_GDEXT_ENTRIES.iter())
            .find(|f| f.x86 == addr)
            .map(|f| f.x86_span)
            .expect("地址必须在表里")
    }

    #[test]
    fn tail_chain_is_abutting() {
        for w in PLANE_TAIL_CHAIN.windows(2) {
            assert_eq!(w[0] + span_of(w[0]), w[1], "{:#x} 与 {:#x} 应当首尾相接", w[0], w[1]);
        }
    }

    #[test]
    fn address_table_is_sane() {
        for f in PLANE_FUNCS.iter().chain(PLANE_GDEXT_ENTRIES.iter()) {
            assert!((0x37b940..0x94eb70).contains(&f.x86), "{} 不在 .text 里", f.name);
            assert!(f.x86_span >= 0x100, "{} 的跨度太小", f.name);
            assert!(f.arm64_len > 0, "{} 缺 arm64 长度", f.name);
        }
        // 两侧相对次序一致（两条独立构建的旁证）
        let order_ok = |xs: Vec<u64>| xs.windows(2).all(|w| w[0] < w[1]);
        assert!(order_ok(PLANE_FUNCS.iter().map(|f| f.x86).collect()));
        assert!(order_ok(PLANE_FUNCS.iter().map(|f| f.arm64).collect()));
    }

    #[test]
    fn moved_transform_is_the_same_function() {
        // 搬家后 `plane::to_pixel` 是同一项的再导出 ⇒ 任意点的结果必须相同。
        for x in [-25.0, -1.5, 0.0, 0.05, 7.25] {
            assert_eq!(crate::_scaffold::plane::to_pixel(x, x), to_pixel(x, x));
        }
    }

    #[test]
    fn init_children_and_plans() {
        let mut p = PlaneIntent::new();
        assert_eq!(PLANE_CHILD_CLASSES, ["AxisDrawer", "EntityDrawer", "EffectDrawer"]);
        let ((sig, handler), events) = p.ready_plan();
        assert_eq!((sig, handler), (RESIZED_SIGNAL, RESIZED_HANDLER));
        assert_eq!(events, READY_EVENTS.iter().map(|(n, _)| *n).collect::<Vec<_>>());
        assert!(p.ready);
        assert_eq!(p.process_plan(), (0, false));
        let r = p.on_obstacle_partial_update(ENTITY_TAG_A, 0.0, 0.0, 0.5);
        assert_eq!(p.partial_updates, vec![r]);
        assert_eq!(r.width(), 40); // 0x4be41f 先取 ceil(0.5)
        assert_eq!(p.process_plan(), (1, true));
    }

    #[test]
    fn plane_never_calls_draw_line() {
        // 有界否定：`draw` 的两个图元槽里没有 `draw_line` 的槽。
        assert_ne!(DRAW_SET_TRANSFORM_SLOT, DRAW_LINE_SLOT);
        assert_ne!(DRAW_RECT_SLOT, DRAW_LINE_SLOT);
        assert_eq!(DRAW_LINE_CALLS_IN_PLANE, 0);
    }

    // -----------------------------------------------------------------------
    // T102 落码：`on_resized`（x86 0x4bddb0）的尾部语义
    //
    // 期望值来自 `addr_probe.py dis 0x4bddb0` 的 12 条指令（见 `reset_partial_updates` 的文档），
    // 不来自我方实现的输出（`AGENTS.md` §0.5）。
    // -----------------------------------------------------------------------

    /// 尾部 = 「清空 + 压一个覆盖全画布的 16 字节元素」。
    ///
    /// 逐位依据：`0x4bde90 len=0` → `0x4bde98 cmp cap,0` → `0x4bdea3 槽 0x9bbdf0→0x460e50`
    /// （RawVec 增长，`min cap 4`）→ `0x4bdead movaps 0x19c0e0 的四个坐标` → `0x4bdeb4 movups [ptr]`
    /// → `0x4bdeb7 len=1`。
    #[test]
    fn on_resized_tail_resets_partial_updates_to_one_full_canvas_rect() {
        let mut rects = vec![
            PixelRect { min_x: 1, min_y: 2, max_x: 3, max_y: 4 },
            PixelRect { min_x: -9, min_y: -9, max_x: 9, max_y: 9 },
        ];
        reset_partial_updates(&mut rects);
        assert_eq!(rects.len(), 1, "尾部把 len 置 1（0x4bdeb7）");
        assert_eq!(
            rects[0],
            PixelRect { min_x: 0, min_y: 0, max_x: 1000, max_y: 600 },
            "写进去的是 0x19c0e0 的四个坐标（0x4bdead/0x4bdeb4）"
        );
        // 元素大小必须是 16 B —— 这是"`movups` 写 16 字节 = 一个元素"的前提
        assert_eq!(std::mem::size_of::<PixelRect>(), 16);
        // 幂等：再调一次还是 1 个
        reset_partial_updates(&mut rects);
        assert_eq!(rects, vec![PixelRect { min_x: 0, min_y: 0, max_x: 1000, max_y: 600 }]);
    }

    /// `on_resized` 的引擎调用链：`get_size` 1 次 + `set_size` 3 次，都是 `Control` 的方法。
    ///
    /// 槽→thunk→`(类名, 方法名)` 三对字面量是**逐位**（`docs/06-verification.md` (6-148.2) 的 C2 自校验：
    /// gdext 助手 thunk 必须解不出名字，引擎方法 thunk 必须解得出来）。
    #[test]
    fn on_resized_slots_resolve_to_control_methods() {
        assert_eq!(
            ON_RESIZED_ENGINE_SLOTS.map(|s| (s.0, s.1)),
            [("Control", "get_size"), ("Control", "set_size")]
        );
        assert_eq!(ON_RESIZED_ENGINE_SLOTS.map(|s| s.2), [0x9bb000, 0x9bc0c8]);
        assert_eq!(ON_RESIZED_ENGINE_SLOTS.map(|s| s.3), [0x8925f0, 0x8910e0]);
        // 三个子节点字段 step 0x18（Ragd 24 B），起点 0xc8
        assert_eq!(ON_RESIZED_CHILD_OFFSETS, [0xc8, 0xe0, 0xf8]);
        for w in ON_RESIZED_CHILD_OFFSETS.windows(2) {
            assert_eq!(w[1] - w[0], 0x18, "子节点句柄 24 B 一份");
        }
    }
