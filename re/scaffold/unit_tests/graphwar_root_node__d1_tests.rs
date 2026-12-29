    use super::*;
    use crate::_scaffold::re_meta::graphwar_root_node::READY_NODES;
    use crate::graphwar_root_node::{screen_swap, ScreenSwap, SPECIAL_MAP_KEYS};

    #[test]
    fn broadcast_port_is_read_after_the_engine_separator() {
        let port = |args: &[&str]| {
            let argv = crate::graphwar_root_node::user_args_from(args.iter().map(|s| s.to_string()));
            initial_options(argv).broadcast_port
        };
        assert_eq!(port(&["game"]), 42968);
        assert_eq!(port(&["game", "--broadcast-port", "65432"]), 42968);
        assert_eq!(port(&["game", "--", "--broadcast-port", "0"]), 0);
        assert_eq!(port(&["game", "--", "--broadcast-port=65535"]), 65535);
        assert_eq!(port(&["game", "--", "--broker-address=[::1]:80", "--broadcast-port", "65432"]), 65432);
    }

    #[test]
    fn requested_server_port_keeps_zero_separate_from_no_argument() {
        let parse = |args: &[&str]| {
            let argv = crate::graphwar_root_node::user_args_from(args.iter().map(|s| s.to_string()));
            initial_options(argv).server_port
        };
        assert_eq!(parse(&["game", "--server-port=42"]), None);
        assert_eq!(parse(&["game", "--", "--broadcast-port", "42"]), None);
        assert_eq!(parse(&["game", "--", "--server-port", "0"]), Some(0));
        assert_eq!(parse(&["game", "--", "--server-port=65535"]), Some(65535));
    }

    #[test]
    fn direct_address_precedes_directory_and_diagnostic_fallback() {
        let endpoint = |args: &[&str], cfg: Option<&str>, url: Option<&str>, headless| {
            let argv = crate::graphwar_root_node::user_args_from(args.iter().map(|s| s.to_string()));
            let diagnostic = argv.iter().any(|arg| diagnostic_arg(arg));
            broker_endpoint(initial_options(argv).broker_address, cfg, url, || headless || diagnostic)
        };
        let directory = BrokerEndpoint::Directory(DEFAULT_BROKER_URL.to_owned());
        assert_eq!(endpoint(&["game"], None, None, false), Some(directory.clone()));
        assert_eq!(endpoint(&["game"], None, None, true), None);
        assert_eq!(endpoint(&["game", "--", "--shots=shots"], None, None, false), None);
        assert_eq!(endpoint(&["game"], Some("off"), None, false), None);
        assert_eq!(endpoint(&["game"], Some("bad"), None, false), None);
        let url = "http://127.0.0.1:1234/address";
        assert_eq!(endpoint(&[], None, Some(url), true), Some(BrokerEndpoint::Directory(url.to_owned())));
        let local = BrokerEndpoint::Direct("127.0.0.1:9090".parse().unwrap());
        assert_eq!(endpoint(&[], Some("127.0.0.1:9090"), Some(url), true), Some(local));
        let direct = BrokerEndpoint::Direct("[::1]:90".parse().unwrap());
        assert_eq!(endpoint(&["game", "--broker-address", "[::1]:90"], None, None, false), Some(directory));
        for args in [
            &["game", "--", "--broker-address", "[::1]:90"][..],
            &["game", "--", "--broker-address=[::1]:90"],
        ] {
            assert_eq!(endpoint(args, Some("off"), Some(url), true), Some(direct.clone()));
        }
    }

    #[test]
    fn explicit_broker_options_never_require_display_or_diagnostic_state() {
        let address = "[fe80::1%8]:9090".parse().unwrap();
        let direct = Some(BrokerEndpoint::Direct(address));
        let unexpected = || panic!("queried the default directory policy for an explicit endpoint");
        assert_eq!(broker_endpoint(Some(address), Some("off"), None, unexpected), direct);
        assert_eq!(broker_endpoint(None, Some(" [fe80::1%8]:9090 "), Some(""), unexpected), direct);
        assert_eq!(broker_endpoint(None, Some("invalid"), Some("http://unused"), unexpected), None);
        assert_eq!(broker_endpoint(None, None, Some("  "), unexpected), None);
        assert_eq!(broker_endpoint(None, None, Some(" http://loopback "), unexpected),
            Some(BrokerEndpoint::Directory("http://loopback".into())));
    }

    /// 三个 holder 名字就是 `READY_NODES`（不是重新编的）。
    #[test]
    fn holder_names_are_the_ready_nodes() {
        assert_eq!(HOLDER_NAMES.len(), 3);
        assert_eq!(HOLDER_NAMES, ["ScreensControl", "IAP_holder", "Ad_holder"]);
        for (name, node) in HOLDER_NAMES.iter().zip(READY_NODES.iter()) {
            assert_eq!(*name, node.name);
            assert_eq!(name.len(), node.len as usize);
            // holder 不是屏
            assert!(Screen::from_name(name).is_err());
        }
    }

    /// 屏表条目数 = 15，且每个名字都能往返。
    #[test]
    fn screen_table_is_fifteen_round_trip_names() {
        assert_eq!(ALL_SCREENS.len(), 15);
        for s in ALL_SCREENS {
            assert_eq!(Screen::from_name(s.name()), Ok(s));
        }
    }

    /// 切屏决策表：本类转发过去的就是这条式子（用模块的纯函数对一遍）。
    #[test]
    fn forwarding_agrees_with_the_module_decision_table() {
        // 命中非 PlayScreen ⇒ Show（可见性 true）
        assert_eq!(screen_swap("Campaign", "Campaign", false, false), ScreenSwap::Show);
        assert_eq!(
            screen_swap("Campaign", "Campaign", false, false).visible(),
            Some(true)
        );
        // PlayScreen 命中 + ads_slot + 原先不可见（隐藏 → 可见）⇒ 先 destroy_ad_view 再显示
        let hit = screen_swap("PlayScreen", "PlayScreen", true, false);
        assert_eq!(hit, ScreenSwap::ShowAndDestroyAdView);
        assert_eq!(hit.deferred_method(), Some("destroy_ad_view"));
        // PlayScreen 已可见再次命中 ⇒ 不重复拆广告
        assert_eq!(screen_swap("PlayScreen", "PlayScreen", true, true), ScreenSwap::Show);
        // PlayScreen 未命中 + ads_slot + 可见 ⇒ 先 create_ad_view 再隐藏
        let miss = screen_swap("PlayScreen", "Campaign", true, true);
        assert_eq!(miss, ScreenSwap::HideAndCreateAdView);
        assert_eq!(miss.deferred_method(), Some("create_ad_view"));
        // background 未命中 ⇒ 不碰
        assert_eq!(screen_swap(SPECIAL_MAP_KEYS[0], "Campaign", true, true), ScreenSwap::Leave);
        assert_eq!(ScreenSwap::Leave.visible(), None);
    }

    /// 管理器计数：25 个槽、22 个注册点（两个数不是一回事）。
    #[test]
    fn manager_counts_are_two_different_numbers() {
        assert_eq!(MODULES.len(), 25);
        assert_eq!(MANAGER_REGISTRATION_COUNT, 22);
        assert!(MANAGER_REGISTRATION_COUNT <= MODULES.len());
        // 表里的名字都是原版类名（首字母大写、带 Graphwar 前缀的占多数）
        let mut names: Vec<&str> = MODULES.iter().map(|m| m.name).collect();
        names.sort_unstable();
        names.dedup();
        assert_eq!(names.len(), MODULES.len(), "模块名不许重复（节点名要唯一）");
        assert!(names.iter().all(|n| !n.is_empty()));
    }

    /// `Ad_holder` 的目标类名与模块常量一致。
    #[test]
    fn ad_holder_class_is_the_module_class() {
        assert_eq!(AD_HOLDER_CLASS, crate::graphwar_ad_switch::CLASS);
        assert_eq!(AD_HOLDER_CLASS, "GraphwarAdSwitch");
    }
