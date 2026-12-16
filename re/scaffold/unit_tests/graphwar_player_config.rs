    use super::GraphwarPlayerConfig;

    #[test]
    fn profile_defaults_before_load_follow_the_target() {
        // tools/profile_platforms.py 执行五个发行库的 new，在第一次 load 取样。
        let desktop = GraphwarPlayerConfig::before_load(false);
        let android = GraphwarPlayerConfig::before_load(true);
        assert!(desktop.selection_unlocked);
        assert!(!android.selection_unlocked);
        assert!(!android.muted);
        assert_eq!(
            GraphwarPlayerConfig { selection_unlocked: true, ..android.clone() },
            desktop,
        );
        let expected = if cfg!(target_os = "android") { android } else { desktop };
        assert_eq!(GraphwarPlayerConfig::default(), expected);
    }
