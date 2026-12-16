    use super::*;

    /// `ready` 接的是原版那三对，而且**信号名与处理函数名不同名**（与 GraphwarButton 对照）。
    #[test]
    fn ready_wiring_pairs_are_the_original_three() {
        assert_eq!(
            finput::SIGNAL_WIRING,
            [
                ("size_changed", "on_size_changed"),
                ("text_changed", "on_text_change"),
                ("text_submitted", "on_text_submitted"),
            ]
        );
        for (signal, handler) in finput::SIGNAL_WIRING {
            assert_ne!(signal, handler, "这一组本来就是两个不同的名字");
            assert_eq!(finput::handler_for_signal(signal), Some(handler));
            assert_eq!(finput::signal_for_handler(handler), Some(signal));
        }
    }

    /// 纯逻辑只移除 ASCII 空格。
    #[test]
    fn the_only_preprocessing_is_space_stripping() {
        assert_eq!(finput::strip_spaces("sin ( x )"), "sin(x)");
        // 不转 π、不小写、不动其它空白 —— 那都在解析器里。
        assert_eq!(finput::strip_spaces("PI + π"), "PI+π");
    }

    #[test]
    fn caret_and_composed_text_are_distinct() {
        let key = |u| finput::gui_input_key_action(true, false, 94, u);
        assert_eq!(key(94), None);
        assert_eq!(key(0).as_deref(), Some("^"));
        assert_eq!(key(0xe2).as_deref(), Some("^a"));
        assert_eq!(key(0xc2).as_deref(), Some("^A"));
        assert_eq!(key(0x3c0), None);
    }

    /// 提交路径不改写文本（本类的 `on_text_submitted` 就是照这一条写的）。
    #[test]
    fn signal_retains_the_submitted_text() {
        assert_eq!(finput::submit_intent(" s in ( x ) "), ("fire", " s in ( x ) "));
    }
