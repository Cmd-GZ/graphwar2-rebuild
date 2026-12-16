    use super::*;

    /// 记录调用顺序的假 sink。
    #[derive(Default)]
    struct FakeIcons {
        nodes: Vec<String>,
        visible: Vec<(u32, bool)>,
        cached: Vec<VictoryTextureKind>,
        textures: Vec<(VictoryTextureKind, u32)>,
        set_textures: Vec<(u32, u32)>,
    }

    impl VictoryIconSink for FakeIcons {
        type Node = u32;
        type Texture = u32;

        fn get_node_by_name_rec(&mut self, name: &str) -> Option<u32> {
            self.nodes.push(name.to_string());
            Some(self.nodes.len() as u32)
        }
        fn set_visible(&mut self, node: u32, visible: bool) {
            self.visible.push((node, visible));
        }
        fn has_cached_texture(&self, kind: VictoryTextureKind, _graphics_id: u32) -> bool {
            self.cached.contains(&kind)
        }
        fn get_texture(&mut self, kind: VictoryTextureKind, graphics_id: u32) -> Option<u32> {
            self.textures.push((kind, graphics_id));
            Some(100 + kind as u32)
        }
        fn call_set_texture(&mut self, node: u32, texture: u32) {
            self.set_textures.push((node, texture));
        }
    }

    /// 节点名 = `"VictoryPlayerContainer"` + 十进制序号；取节点顺序固定；三层贴图顺序固定。
    #[test]
    fn victory_icon_names_and_order_come_from_the_binary() {
        let mut s = FakeIcons::default();
        s.cached = vec![
            VictoryTextureKind::Skin,
            VictoryTextureKind::Face,
            VictoryTextureKind::Hat,
        ];
        let n = GraphwarPlayScreenControl::add_player_victory_icon(&mut s, 7, 42);
        assert_eq!(n, 3);
        assert_eq!(
            s.nodes,
            vec![
                "VictoryPlayerContainer42".to_string(),
                "SkinIcon".to_string(),
                "FaceIcon".to_string(),
                "HatIcon".to_string(),
            ],
            "顺序 = 0x3e0ce4 → 0x3e0d50 → 0x3e0dcc → 0x3e0e48"
        );
        assert_eq!(s.visible, vec![(1u32, true)], "0x3e0ecc set_visible(容器, true)");
        assert_eq!(
            s.set_textures,
            vec![(2u32, 100u32), (3, 101), (4, 102)],
            "SkinIcon/FaceIcon/HatIcon 各一次 set_texture，顺序 = 皮肤→脸→帽子"
        );
        assert!(s.textures.iter().all(|&(_, gid)| gid == 7), "三张表都用第 1 个实参做键");
    }

    /// 缓存里没有 ⇒ 该块整段跳过（原版先看表长度 + 查键，查不到就不调 get_*_texture）。
    #[test]
    fn missing_cache_entry_skips_that_block() {
        let mut s = FakeIcons::default();
        s.cached = vec![VictoryTextureKind::Hat];
        let n = GraphwarPlayScreenControl::add_player_victory_icon(&mut s, 9, 0);
        assert_eq!(n, 1);
        assert_eq!(s.set_textures, vec![(4u32, 102u32)], "只有 HatIcon 被刷");
        assert_eq!(s.textures, vec![(VictoryTextureKind::Hat, 9u32)]);
    }

    /// 容器名按**十进制**拼（`<u32>::_fmt` + `w2 = 0xa`）。
    #[test]
    fn container_name_uses_decimal_index() {
        let mut s = FakeIcons::default();
        GraphwarPlayScreenControl::add_player_victory_icon(&mut s, 1, 255);
        assert_eq!(s.nodes[0], "VictoryPlayerContainer255");
    }

    /// 两个 `update_*_button_texture`：空表 / 缺键都返回 false；命中才设图标。
    #[test]
    fn button_icon_updates_follow_the_same_shape() {
        #[derive(Default)]
        struct FakeButtons {
            empty: Vec<IconTable>,
            present: Vec<(IconTable, u8)>,
            set: Vec<(ButtonSlot, u32)>,
        }
        impl ButtonIconSink for FakeButtons {
            type Texture = u32;
            fn icon_table_is_empty(&self, table: IconTable) -> bool {
                self.empty.contains(&table)
            }
            fn icon_for_index(&mut self, table: IconTable, index: u8) -> Option<u32> {
                if self.present.contains(&(table, index)) {
                    Some(u32::from(index) + 1)
                } else {
                    None
                }
            }
            fn set_button_icon(&mut self, button: ButtonSlot, icon: u32) {
                self.set.push((button, icon));
            }
        }

        // 空表 ⇒ 一次都不设
        let mut b = FakeButtons { empty: vec![IconTable::Names, IconTable::ViewFunction], ..Default::default() };
        assert!(!GraphwarPlayScreenControl::update_names_button_texture(&mut b, 3));
        assert!(!GraphwarPlayScreenControl::update_view_function_button_texture(&mut b, 3));
        assert!(b.set.is_empty());

        // 缺键 ⇒ 不设；命中 ⇒ 设到正确的槽位
        let mut b = FakeButtons::default();
        assert!(!GraphwarPlayScreenControl::update_names_button_texture(&mut b, 5));
        b.present = vec![(IconTable::Names, 5u8), (IconTable::ViewFunction, 6u8)];
        assert!(GraphwarPlayScreenControl::update_names_button_texture(&mut b, 5));
        assert!(GraphwarPlayScreenControl::update_view_function_button_texture(&mut b, 6));
        assert_eq!(
            b.set,
            vec![(ButtonSlot::Names, 6u32), (ButtonSlot::ViewFunction, 7u32)],
            "names 用 self+0x58 / view_function 用 self+0x48"
        );
    }

    /// 常量与反汇编里的串/长度逐条对上。
    #[test]
    fn victory_icon_constants_match_the_binary() {
        assert_eq!(VICTORY_SLOT_PREFIX.len(), 22, "arm64 0x3e0b98 mov w0,#0x16");
        assert_eq!(VICTORY_SLOT_PREFIX, "VictoryPlayerContainer");
        assert_eq!(VICTORY_ICON_NODES, ["SkinIcon", "FaceIcon", "HatIcon"]);
        assert_eq!(ICON_SET_TEXTURE.len(), 11, "Object::call 的 w2 = 0xb");
        assert_eq!(ICON_SET_TEXTURE, "set_texture");
        assert_eq!(
            VictoryTextureKind::ALL,
            [VictoryTextureKind::Skin, VictoryTextureKind::Face, VictoryTextureKind::Hat]
        );
    }
