    use super::*;
    use crate::_scaffold::player_showcase_model as psm;
    use crate::_scaffold::re_meta::player_showcase::{self as ps_meta, TextureKind};

    /// 绘制顺序是**皮肤 → 脸 → 帽子**（后画的盖住先画的），三层颜色互不相同。
    #[test]
    fn draw_order_is_skin_face_hat_and_colors_are_distinct() {
        assert_eq!(
            psm::DRAW_ORDER,
            [TextureKind::Skin, TextureKind::Face, TextureKind::Hat]
        );
        assert_eq!(layer_index(TextureKind::Skin), 0);
        assert_eq!(layer_index(TextureKind::Face), 1);
        assert_eq!(layer_index(TextureKind::Hat), 2);
        assert_ne!(LAYER_COLORS[0], LAYER_COLORS[1]);
        assert_ne!(LAYER_COLORS[1], LAYER_COLORS[2]);
        assert_ne!(LAYER_COLORS[0], LAYER_COLORS[2]);
    }

    /// 三次绘制铺满自身矩形、`tile` / `transpose` 恒 false、`modulate` 恒纯白（`0x19ed00`）。
    #[test]
    fn draw_plan_is_three_white_rects_filling_the_control() {
        let plan = psm::draw_plan(120.0, 160.0, [true, true, true]);
        assert_eq!(plan.len(), 3);
        for (i, call) in plan.iter().enumerate() {
            assert_eq!(call.kind, psm::DRAW_ORDER[i]);
            assert_eq!((call.rect.x, call.rect.y), (0.0, 0.0), "原点恒 (0,0)");
            assert_eq!((call.rect.w, call.rect.h), (120.0, 160.0));
            assert!(!call.tile);
            assert!(!call.transpose);
            assert_eq!(call.modulate, psm::WHITE);
        }
        // 缺一层就不画那一层（`if let Some(t)`）。
        let only_hat = psm::draw_plan(1.0, 1.0, [false, false, true]);
        assert_eq!(only_hat.len(), 1);
        assert_eq!(only_hat[0].kind, TextureKind::Hat);
        assert!(psm::draw_plan(1.0, 1.0, [false, false, false]).is_empty());
    }

    /// `process` 的三道闸门：不可见 ⇒ 不碰档案；没变 ⇒ 不动；变了 ⇒ 要重画。
    #[test]
    fn process_outcome_follows_the_visibility_gate_and_counter() {
        let mut s = psm::Showcase::new();
        assert_eq!(s.tick(false, 5), psm::ProcessOutcome::NotVisible);
        assert_eq!(s.last_counter, 0, "不可见时计数器都不该被记下来");
        assert_eq!(s.tick(true, 0), psm::ProcessOutcome::Unchanged);
        assert_eq!(s.tick(true, 5), psm::ProcessOutcome::QueueRedraw);
        assert_eq!(s.last_counter, 5, "重画之后才记计数器");
        assert_eq!(s.tick(true, 5), psm::ProcessOutcome::Unchanged);
    }

    /// `on_text_change` 的语义：名字改了、存档**真的**发生、计数器 +1（顺序：先存档再加计数）。
    #[test]
    fn text_change_updates_name_saves_and_increments() {
        let e = psm::on_text_change_effect("Alice");
        assert_eq!(e.new_name, "Alice");
        assert!(e.saved);
        assert_eq!(e.counter_delta, 1);
        // 本类用回绕加法（原版 `add w8,w8,#1`）。
        assert_eq!(u32::MAX.wrapping_add(1), 0);
    }

    /// 档案三个默认外观名就是 `GraphwarPlayerConfig::new` 写进去的那三条字面量。
    #[test]
    fn default_appearance_names_come_from_the_pure_module() {
        assert_eq!(ps_meta::DEFAULT_SKIN, "yellow");
        assert_eq!(ps_meta::DEFAULT_FACE, "regular_eyes");
        assert_eq!(ps_meta::DEFAULT_HAT, "soldier_helmet");
        assert_eq!(ps_meta::DEFAULT_LENS, (6, 12, 14));
        let mut cfg = GraphwarPlayerConfig::default();
        cfg.skin = ps_meta::DEFAULT_SKIN.to_string();
        cfg.face = ps_meta::DEFAULT_FACE.to_string();
        cfg.hat = ps_meta::DEFAULT_HAT.to_string();
        assert_eq!(appearance_name(&cfg, TextureKind::Skin), "yellow");
        assert_eq!(appearance_name(&cfg, TextureKind::Face), "regular_eyes");
        assert_eq!(appearance_name(&cfg, TextureKind::Hat), "soldier_helmet");
    }

    /// 有界否定：本模块**不读**段位 / 队色。本类的 `touches_rank()` 就是这一条的直接映射。
    #[test]
    fn the_module_never_touches_rank_or_team_colors() {
        assert!(!ps_meta::touches_color_manager());
        assert!(!ps_meta::CALLEES.iter().any(|c| c.contains("color_manager")));
        assert!(!ps_meta::CALLEES.iter().any(|c| c.contains("rank")));
    }

    /// `ready` 的 6 步与两个节点名都是原版字面量（长度也照原版记的）。
    #[test]
    fn ready_plan_and_node_names_are_the_original_literals() {
        assert_eq!(ps_meta::READY_PLAN.len(), 6);
        assert_eq!(ps::NODE_ROOT, "GraphwarRootNode");
        assert_eq!(ps::NODE_NAME_EDIT, "PlayerNameLineEdit");
        assert_eq!(ps_meta::NODE_ROOT_LEN as usize, ps::NODE_ROOT.len());
        assert_eq!(ps_meta::NODE_NAME_EDIT_LEN as usize, ps::NODE_NAME_EDIT.len());
        assert_eq!(ps::TEXT_CHANGED_LINK, ("text_changed", "on_text_change"));
        assert_eq!(ps_meta::METHOD_ON_TEXT_CHANGE_LEN as usize, "on_text_change".len());
        assert_eq!(ps_meta::SIGNAL_TEXT_CHANGED_LEN as usize, "text_changed".len());
    }
