    use crate::_scaffold::re_meta::entity_drawer as metadata;
    use super::*;
    use crate::_scaffold::entity_drawer_model;

    /// 默认外观 = `GraphwarPlayerConfig::new` 那三条字面量（arm64 `0x39152c..0x3915a4`）。
    ///
    /// 真机节点树 dump 里皮肤正好是 `res://skins/yellow.svg`（`docs/16-client.md` §2.1.10）。
    /// 这条测试钉住"我们没换成别的默认值"。
    #[test]
    fn default_look_is_the_player_config_triple() {
        let look = EntityLook::default_look();
        assert_eq!(look.skin, "yellow");
        assert_eq!(look.face, "regular_eyes");
        assert_eq!(look.hat, "soldier_helmet");
        // 三个名字**必须**在 `GraphwarTextureLoader` 的三张表里（否则一上手就退化）
        assert!(crate::graphwar_texture_loader::SKINS.contains(&look.skin.as_str()));
        assert!(crate::graphwar_texture_loader::FACES.contains(&look.face.as_str()));
        assert!(crate::graphwar_texture_loader::HATS.contains(&look.hat.as_str()));
    }

    /// 资产路径换算：`res://skins/yellow.svg` → `res://assets/skins/yellow.ctex`（+ 三个备选）。
    #[test]
    fn asset_candidates_only_swap_the_extension() {
        let got = asset_candidates(DEFAULT_ASSETS_ROOT, "res://skins/yellow.svg");
        assert_eq!(got.len(), TEXTURE_EXTS.len());
        assert_eq!(got[0], "res://assets/skins/yellow.ctex");
        assert_eq!(got[1], "res://assets/skins/yellow.png");
        assert_eq!(got[2], "res://assets/skins/yellow.webp");
        assert_eq!(got[3], "res://assets/skins/yellow.svg");
        // 目录与名字一个字不改（原版表的 119 条是证据，换算层不许"顺手修"）
        for c in &got {
            assert!(c.starts_with("res://assets/skins/yellow."), "{c}");
        }
        // 资产根可换（验收脚本用空串模拟"没有 assets 的机器"）
        assert_eq!(
            asset_candidates("", "res://faces/no_face.svg")[0],
            "/faces/no_face.ctex"
        );
    }

    /// 三张表里的 **68** 个名字（23 皮肤 + 17 脸 + 28 帽子）都能换算出一组候选路径。
    ///
    /// 名字表在 `src/graphwar_texture_loader.rs`（原版 `.rodata` 逐条抠的），本文件不复制。
    #[test]
    fn every_table_name_maps_to_candidates() {
        use crate::graphwar_texture_loader::{path_of, TextureKind, FACES, HATS, SKINS};
        for name in SKINS {
            let c = asset_candidates(DEFAULT_ASSETS_ROOT, &path_of(TextureKind::Skin, name));
            assert_eq!(c.len(), TEXTURE_EXTS.len());
            assert!(c[0].starts_with("res://assets/skins/"), "{name}: {}", c[0]);
        }
        for name in FACES {
            let c = asset_candidates(DEFAULT_ASSETS_ROOT, &path_of(TextureKind::Face, name));
            assert!(c[0].starts_with("res://assets/faces/"), "{name}: {}", c[0]);
        }
        for name in HATS {
            let c = asset_candidates(DEFAULT_ASSETS_ROOT, &path_of(TextureKind::Hat, name));
            assert!(c[0].starts_with("res://assets/hats/"), "{name}: {}", c[0]);
        }
        assert_eq!(SKINS.len() + FACES.len() + HATS.len(), 68);
    }

    /// 三张 sprite 各对应 loader 的一张表；名字标签没有表。
    #[test]
    fn texture_kind_matches_the_three_loader_tables() {
        assert_eq!(texture_kind(EntityChildNode::SkinSprite), Some(TextureKind::Skin));
        assert_eq!(texture_kind(EntityChildNode::FaceSprite), Some(TextureKind::Face));
        assert_eq!(texture_kind(EntityChildNode::HatSprite), Some(TextureKind::Hat));
        assert_eq!(texture_kind(EntityChildNode::NameLabel), None);
        // 缓存键要带种类：`bot_0` 在 skins 与 faces 两张表里都有，光用名字会串表。
        for kind in entity_drawer_model::ENTITY_CHILD_NODES.iter().filter(|k| k.is_sprite()) {
            let look = EntityLook::default_look();
            assert!(look.name_for(*kind).is_some(), "{kind:?} 应该有名字");
        }
        assert_eq!(EntityLook::default_look().name_for(EntityChildNode::NameLabel), None);
    }

    /// 子节点顺序：前三个是 sprite，最后一个是名字标签（原版 `ENTITY_CHILD_NODES`）。
    #[test]
    fn child_node_order_is_three_sprites_then_label() {
        let kinds = entity_drawer_model::ENTITY_CHILD_NODES;
        assert_eq!(kinds.len(), 4);
        assert_eq!(LAYER_COLORS.len(), 3, "三层贴图各有颜色");
        for (i, kind) in kinds.iter().enumerate() {
            assert_eq!(
                kind.is_sprite(),
                i < 3,
                "第 {i} 个应是 {:?}",
                if i < 3 { "sprite" } else { "名字标签" }
            );
            assert_eq!(kind.is_sprite(), kind.texture_method().is_some());
        }
        assert_eq!(kinds[3], EntityChildNode::NameLabel);
    }

    /// 三层贴图的颜色**互不相同**（不然验收脚本里"三个 sprite 贴图不同"就没意义）。
    #[test]
    fn layer_colors_are_distinct_and_cover_all_sprites() {
        let mut seen = std::collections::BTreeSet::new();
        for kind in entity_drawer_model::ENTITY_CHILD_NODES.iter().filter(|k| k.is_sprite()) {
            let method = kind.texture_method().expect("sprite 一定有贴图方法名");
            let color = layer_color(method);
            // `color` 是 f32 元组，转成整数键比较。
            let key = [
                (color.0 * 1000.0) as i64,
                (color.1 * 1000.0) as i64,
                (color.2 * 1000.0) as i64,
            ];
            assert!(seen.insert(key), "{method} 的颜色与别人重复");
        }
        assert_eq!(seen.len(), 3);
    }

    /// `relayout` 用的算式与 GDScript 侧手算的期望值一致：**这是那个节点验收脚本的 Rust 版**。
    ///
    /// 控件 `500×300`、队伍色 `0x000000ff`（不翻面）、贴图宽 `8`、棋盘 `(5, 5)`：
    /// `k = 500/50 = 10`、`unit = 128/8 = 16`
    /// ⇒ `position = (250 + 1·10·5, 150 − 10·5) = (300, 100)`
    /// ⇒ `scale = ((1·10/60)·16, (10/−60)·16) = (160/60, −160/60) = (2.6667, −2.6667)`、`flip_h = true`。
    /// ⚠️ **2026-11-26 更正**：旧期望是 `(16/60, −160/60)` —— x 分量漏了 `k`（复原错误，
    /// 见 `src/entity_drawer.rs::sprite_transform` 的"2026-11-26 更正"段与 `docs/06-verification.md` (6-58)）。
    /// 本条在 `--features gdext-bindings` 下才编译，所以默认 `cargo test` 抓不到它。
    #[test]
    fn sprite_transform_matches_the_hand_computed_expectation() {
        let t = entity_drawer::sprite_transform(
            BoardVec2::new(500.0, 300.0),
            DEFAULT_TEAM_COLOR as u32,
            8,
            5.0,
            5.0,
        );
        assert!((t.position.x - 300.0).abs() < 1e-4, "x={}", t.position.x);
        assert!((t.position.y - 100.0).abs() < 1e-4, "y={}", t.position.y);
        assert!((t.scale.x - 160.0 / 60.0).abs() < 1e-6, "sx={}", t.scale.x);
        assert!((t.scale.y + 160.0 / 60.0).abs() < 1e-6, "sy={}", t.scale.y);
        // 同一张贴图等比：两分量绝对值相等（旧公式下二者差 10 倍）
        assert!((t.scale.x.abs() - t.scale.y.abs()).abs() < 1e-6);
        assert!(t.flip_h, "x > 0 ⇒ flip_h");
    }

    /// 默认队伍色不许翻面（验收脚本靠这一点手算位置）。
    #[test]
    fn default_team_color_does_not_mirror() {
        assert!(!entity_drawer::team_mirror(DEFAULT_TEAM_COLOR as u32));
        assert_eq!(
            entity_drawer::team_mirror_sign(DEFAULT_TEAM_COLOR as u32),
            1.0
        );
        // 绿色队伍（`g` 置位且 `r` 不置位）⇒ 翻面。判据见 `entity_drawer::team_mirror`。
        assert!(entity_drawer::team_mirror(0x0000_ff00));
        assert_eq!(entity_drawer::team_mirror_sign(0x0000_ff00), -1.0);
    }

    /// 死亡淡出：验收脚本要断言的三档（`0 → 1.0`、`30 → 0.5`、`>=60 → 0.0`）。
    #[test]
    fn death_alpha_three_reference_points() {
        assert_eq!(entity_drawer::death_alpha(0), 1.0);
        assert!((entity_drawer::death_alpha(30) - 0.5).abs() < 1e-12);
        assert_eq!(entity_drawer::death_alpha(60), 0.0);
        assert_eq!(entity_drawer::death_alpha(1000), 0.0);
    }

    /// 名字标签布局：直接用原版算式跑一遍，确认不会 panic 且位置在控件内。
    #[test]
    fn name_label_layout_stays_inside_the_control() {
        let layout = entity_drawer::name_label_layout(
            BoardVec2::new(120.0, 20.0), // 标签尺寸
            BoardVec2::new(100.0, 18.0), // 最小尺寸
            DEFAULT_TEAM_COLOR as u32,
            5.0,
            5.0,
            1.0,
        );
        assert!((0.0..=120.0).contains(&layout.position.x), "{:?}", layout);
        assert_eq!(layout.modulate.a, 1.0);
    }

    /// The preview uses the sprite projection for the same board point.
    #[test]
    fn ring_projection_reuses_the_sprite_projection() {
        let size = BoardVec2::new(500.0, 300.0);
        let center = ring_center_px(size, DEFAULT_TEAM_COLOR as u32, BoardVec2::new(5.0, 5.0));
        assert!((center.x - 300.0).abs() < 1e-4, "x={}", center.x);
        assert!((center.y - 100.0).abs() < 1e-4, "y={}", center.y);
        assert!((ring_canvas_scale(size) - 10.0).abs() < 1e-9);
    }

    /// Linux draw_set_transform with one local human on turn, first on team 1, then team 2.
    #[test]
    fn ring_transform_matches_each_team_orientation() {
        let size = Vector2::new(500.0, 300.0);
        assert_eq!(ring_transform(size, 0x0001_0001), (250.0, 150.0, 10.0, -10.0));
        assert_eq!(ring_transform(size, 0x0100_0100), (250.0, 150.0, -10.0, -10.0));
    }

    /// 一具准备态士兵发 **6** 条图元：先 3 段弧（`Arc`）、再 3 个箭头（`Polygon`），
    /// 且弧的实参就是 `docs/140` §2 的那几条立即数（10 折点 / 0.3 宽 / 关 AA / `∓H`）。
    ///
    /// 这条测试钉的是"脚手架**没有**偷偷改算术"：它把
    /// [`entity_drawer_model::entity_primitives`] 原样跑一遍，逐条对形参。
    #[test]
    fn ring_issues_three_arcs_then_three_arrows_with_the_immediate_values() {
        let input = entity_drawer::EntityRingInput {
            center: BoardVec2::new(5.0, 5.0),
            pos_radius: 2.0,
            v: 0.0,
            base: None,
            color: entity_drawer::Color::from_packed_rgb(0x0068_7d),
        };
        let prims = entity_drawer_model::entity_primitives(input);
        assert_eq!(prims.len(), RING_PRIMITIVES_PER_ENTITY);
        assert_eq!(RING_PRIMITIVES_PER_ENTITY, 6);

        let h = entity_drawer::HALF_ANGLE_MIN_RAD; // base 查不到 ⇒ 恒 π/6
        let angles = entity_drawer::segment_angles(0.0);
        let radius = entity_drawer::drawn_radius(2.0);

        for (i, prim) in prims.iter().enumerate() {
            match prim {
                entity_drawer_model::Primitive::Polygon { points, colors } => {
                    assert!(i >= 3, "回跳后才绘制箭头，i={i}");
                    assert_eq!(points.len(), 3);
                    assert_eq!(colors.len(), 3, "同一个颜色 3 份（0x4b9c19/0x4b9c3c/0x4b9c5c）");
                    // 尖端在 `r` 上、底边两点在 `r + 0.5` 上
                    let d0 = (points[0].x - 5.0).hypot(points[0].y - 5.0);
                    let d1 = (points[1].x - 5.0).hypot(points[1].y - 5.0);
                    assert!((d0 - radius).abs() < 1e-12, "d0={d0} r={radius}");
                    assert!(
                        (d1 - (radius + entity_drawer::ARROW_RADIUS_DELTA)).abs() < 1e-12,
                        "d1={d1}"
                    );
                }
                entity_drawer_model::Primitive::Arc {
                    radius: r,
                    start_angle,
                    end_angle,
                    point_count,
                    width,
                    antialiased,
                    ..
                } => {
                    assert!(i < 3, "先绘制弧，i={i}");
                    assert_eq!(*point_count, entity_drawer::ARC_POINT_COUNT); // 10
                    assert_eq!(*width, entity_drawer::ARC_WIDTH as f64); // 0.3f32 加宽
                    assert!(!*antialiased); // 关 AA
                    assert_eq!(*r, radius); // f32(pos_radius) × 1.5f32
                    let a = angles[i];
                    assert_eq!(*start_angle, a - h); // subsd @0x4b3620
                    assert_eq!(*end_angle, a + h); // addsd @0x4b362c
                }
            }
        }
    }

    /// 闭合态封顶：`V` 再大，`H` 也只到 `1.0733774899765125`（≈61.5°，单段 123°）。
    #[test]
    fn closed_ring_caps_at_the_documented_half_angle() {
        assert_eq!(
            entity_drawer::half_angle(60.0, Some(0.0)),
            entity_drawer::HALF_ANGLE_MAX_RAD
        );
        // 张开：`V == base` ⇒ H 就是 π/6（单段 60°）
        assert_eq!(
            entity_drawer::half_angle(0.0, Some(0.0)),
            entity_drawer::HALF_ANGLE_MIN_RAD
        );
    }

    /// 通道订阅的那 6 条事件 = `ready` 里那 6 个名字（`0x1c2a95..`），判别值逐条对上。
    ///
    /// 这条把**名字**（`.rodata` 原文，`entity_drawer::READY_EVENTS`）与**判别值**
    /// （`0x3d38f0` 解出来的 `src/events.rs`）钉在一起——两边任何一边改了这里就红。
    #[test]
    fn kernel_events_are_the_six_ready_names() {
        let tags: Vec<u16> = entity_drawer::READY_EVENTS
            .iter()
            .map(|name| {
                crate::_scaffold::events::Event::from_dispatch_name(name)
                    .unwrap_or_else(|| panic!("{name} 不在 0x3d38f0 的派发表里"))
                    .wire_tag()
            })
            .collect();
        assert_eq!(tags, vec![26, 27, 14, 51, 53, 55], "pos/life/removed/skin/face/hat");
        for tag in tags {
            assert!(EntityDrawer::is_kernel_event(tag), "tag {tag} 应被认成订阅事件");
        }
        // 反例：`TurnInfo`(43) 不在那 6 条里（原版 `ready` 里也没有它）
        assert!(!EntityDrawer::is_kernel_event(43));
    }

    // -----------------------------------------------------------------------
    // T102：四个 `get_entity_*` 落码时钉住的**反汇编事实**
    // -----------------------------------------------------------------------
    //
    // 期望值**全部来自 `addr_probe.py dis` 的指令**（`docs/06-verification.md` (6-148.4) 附了逐条指令），
    // 不是来自我方实现的输出（`AGENTS.md` §0.5）。

    /// 三个 sprite getter 的表偏移：**步长恰 0x30**、`cmp` 立即数恰 = 块起点 + 0x18。
    ///
    /// 这两条一起才说明"三个函数是同一段源码的三份实例、只差读哪张表"：
    /// 若某个函数读的是**另一类**字段（例如 8 B 的 `Gd` 槽），步长就不会是 0x30。
    #[test]
    fn getter_name_map_offsets_step_by_hashmap_size() {
        let rows = metadata::ENTITY_GETTER_NAME_MAP_OFFSETS;
        // 层序与原版调用序一致（skin → face → hat，`docs/16` §21.5）
        assert_eq!(
            rows.map(|r| r.3),
            [
                EntityChildNode::SkinSprite,
                EntityChildNode::FaceSprite,
                EntityChildNode::HatSprite
            ]
        );
        // `HashMap<u32, String>` = 48 B ⇒ 三张表相邻
        assert_eq!(rows[1].1 - rows[0].1, 0x30, "face 表应紧跟 skin 表");
        assert_eq!(rows[2].1 - rows[1].1, 0x30, "hat 表应紧跟 face 表");
        // 指令里的 `cmp qword ptr [rsi+imm],0`：imm 恒 = 块起点 + 0x18
        for (name, base, imm, _kind) in rows {
            assert_eq!(imm, base + 0x18, "{name} 的 cmp 立即数应 = 表起点 + 0x18");
        }
        // 实测值（逐位，`addr_probe.py dis 0x4bb6b0 / 0x4bb0a0 / 0x4b9e70`）
        assert_eq!(rows[0].2, 0x60, "skin 的 cmp 立即数（0x4bb6b0）");
        assert_eq!(rows[1].2, 0x90, "face 的 cmp 立即数（0x4bb0a0）");
        assert_eq!(rows[2].2, 0xc0, "hat 的 cmp 立即数（0x4b9e70）");
    }

    /// 第 4 张表（名字标签）的块起点 = 帽子那张 + 0x30；`cmp` 立即数 = 起点 + 0x18。
    ///
    /// 逐位：`addr_probe.py dis 0x4ba4a0` 里出现 `[rsi+0xd8]` 与 `[rsi+0xf0]` 两个立即数。
    #[test]
    fn name_label_map_is_the_fourth_hashmap() {
        let hat_base = metadata::ENTITY_GETTER_NAME_MAP_OFFSETS[2].1;
        let label_base = metadata::ENTITY_GETTER_NAME_LABEL_MAP_BASE;
        assert_eq!(label_base, hat_base + 0x30, "第 4 张表紧跟帽子表");
        assert_eq!(label_base, 0xd8, "0x4ba4a0 里的 [rsi+0xd8]");
        assert_eq!(
            metadata::ENTITY_GETTER_NAME_LABEL_CMP_IMMEDIATE,
            label_base + 0x18,
            "0x4ba4a0 里的 [rsi+0xf0]"
        );
    }

    /// 建节点的三个引擎调用 + 实参常量：`set_texture_filter(4)` → `set_flip_v(true)` → `add_child`。
    ///
    /// 槽→thunk→(类名,方法名) 三对字面量是**逐位**（`docs/06-verification.md` (6-148.2) 的 C2 自校验）；
    /// 实参 `4` / `true` 是 arm64 `0x4bfe10` / `0x4bfe30` 的立即数（**观测**）。
    #[test]
    fn getter_creation_path_is_three_engine_calls() {
        let calls = metadata::ENTITY_GETTER_ENGINE_CALLS;
        assert_eq!(calls.map(|c| c.0), ["set_texture_filter", "set_flip_v", "add_child"]);
        assert_eq!(calls.map(|c| c.2), ["CanvasItem", "Sprite2D", "Node"]);
        // 槽号是 `.got` 里的偏移（逐位）
        assert_eq!(calls.map(|c| c.1), [0x9bc0b8, 0x9bc0c0, 0x9bb260]);
        // 实参常量的真值（同一份 `.rodata`/立即数）
        assert_eq!(entity_drawer_model::SPRITE_TEXTURE_FILTER, 4);
        assert!(entity_drawer::SPRITE_FLIP_V);
    }

    /// 层 → 下标映射与 `ENTITY_CHILD_NODES` 的声明序一致；名字标签不是 sprite。
    ///
    /// 每个 getter 的下标和原版四张表的顺序一致。
    #[test]
    fn sprite_index_mirrors_child_node_order() {
        let sprites: Vec<EntityChildNode> = entity_drawer_model::ENTITY_CHILD_NODES
            .iter()
            .copied()
            .filter(|k| k.is_sprite())
            .collect();
        assert_eq!(sprites.len(), 3);
        for (expected, kind) in sprites.iter().enumerate() {
            assert_eq!(kind.sprite_index(), Some(expected), "{kind:?} 的下标");
        }
        assert_eq!(EntityChildNode::NameLabel.sprite_index(), None);
        // `texture_method` 与 `sprite_index` 必须同进同退（三层都有贴图方法、标签都没有）
        for kind in entity_drawer_model::ENTITY_CHILD_NODES {
            assert_eq!(kind.is_sprite(), kind.texture_method().is_some());
            assert_eq!(kind.is_sprite(), kind.sprite_index().is_some());
        }
    }
