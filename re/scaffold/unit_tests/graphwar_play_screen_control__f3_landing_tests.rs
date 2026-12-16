    use super::*;

    /// 记下 `(节点名, 上抛次数, 布尔)` 的假 sink。
    #[derive(Default)]
    struct FakeSink {
        nodes: Vec<&'static str>,
        upcasts: usize,
        flags: Vec<(usize, bool)>,
    }

    impl WidgetSink for FakeSink {
        type Node = usize;

        fn get_node(&mut self, name: &str) -> Option<usize> {
            // 5 个动作节点都在 `PLAY_WIDGET_NODES` / `REPLAY_WIDGET_NODES` 里；
            // 名字必须是 `'static`，测试里只放这 5 个，别的一律 None。
            let all = [
                PLAY_WIDGET_NODES[0],
                PLAY_WIDGET_NODES[1],
                PLAY_WIDGET_NODES[2],
                REPLAY_WIDGET_NODES[0],
                REPLAY_WIDGET_NODES[1],
            ];
            let idx = all.iter().position(|n| *n == name)?;
            self.nodes.push(all[idx]);
            Some(idx)
        }

        fn upcast_ref(&mut self, node: usize) -> usize {
            self.upcasts += 1;
            node
        }

        fn set_flag(&mut self, node: usize, value: bool) {
            self.flags.push((node, value));
        }
    }

    /// `0x3d9b50` 的 5 个 `esi`：`(0,0,0,1,1)`，节点顺序 = 二进制里的调用顺序。
    #[test]
    fn enable_replay_buttons_sets_the_five_flags_in_order() {
        let mut s = FakeSink::default();
        assert_eq!(GraphwarPlayScreenControl::enable_replay_buttons(&mut s), 5);
        assert_eq!(
            s.flags,
            vec![(0, false), (1, false), (2, false), (3, true), (4, true)]
        );
        assert_eq!(s.upcasts, 5, "每个节点各上抛一次（0x4066c0）");
        assert_eq!(
            s.nodes,
            vec![
                "LeftButtonGrid",
                "RightButtonGrid",
                "FireContainer",
                "LeftReplaysButtonsGrid",
                "RightReplaysButtonsGrid"
            ]
        );
    }

    /// `0x3d9e40` 与上一条**逐项互补**（同一个模板的两份实例化）。
    #[test]
    fn disable_replay_buttons_is_the_exact_complement() {
        let mut a = FakeSink::default();
        let mut b = FakeSink::default();
        GraphwarPlayScreenControl::enable_replay_buttons(&mut a);
        GraphwarPlayScreenControl::disable_replay_buttons(&mut b);
        assert_eq!(a.nodes, b.nodes, "取节点顺序必须一样");
        assert_eq!(b.flags, vec![(0, true), (1, true), (2, true), (3, false), (4, false)]);
        for ((_, va), (_, vb)) in a.flags.iter().zip(b.flags.iter()) {
            assert_eq!(va, &!*vb, "同一节点上两份的布尔必须相反");
        }
    }

    /// 节点缺失 ⇒ 原版在 `0x3d9dfc` / `0x3d9e09` 的 `unwrap` 臂上 panic。
    #[test]
    #[should_panic(expected = "None")]
    fn missing_node_panics_like_the_original_unwrap() {
        struct Empty;
        impl WidgetSink for Empty {
            type Node = usize;
            fn get_node(&mut self, _name: &str) -> Option<usize> {
                None
            }
            fn upcast_ref(&mut self, node: usize) -> usize {
                node
            }
            fn set_flag(&mut self, _node: usize, _value: bool) {}
        }
        GraphwarPlayScreenControl::enable_replay_buttons(&mut Empty);
    }
