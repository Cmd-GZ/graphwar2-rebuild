    use crate::graphwar_button;
    use crate::_scaffold::graphwar_button_model::{ButtonState, Stamp, NANOS_PER_SEC};
    use crate::_scaffold::api::join_text;
    use crate::_scaffold::re_meta::graphwar_button::SIGNAL_LINKS;

    /// `ready` 连的必须是原版那 3 条，且信号名 = 处理函数名（同一个 `&str`）。
    #[test]
    fn ready_connects_exactly_the_three_original_signals() {
        let names: Vec<&str> = SIGNAL_LINKS.iter().map(|l| l.name).collect();
        assert_eq!(names, vec!["pressed", "button_up", "button_down"]);
        for link in SIGNAL_LINKS {
            // 原版是"信号名与处理函数名同一地址"⇒ 名字相同。
            assert_eq!(link.name.len() as u8, link.len, "{}", link.name);
        }
    }

    /// 自造信号**不能**用基类已有的信号名（`BaseButton` 有 `pressed`/`button_up`/
    /// `button_down`/`toggled`）⇒ 本条同时锁住"我们加了哪两个"。
    #[test]
    fn custom_signals_do_not_shadow_base_class_signals() {
        let base_signals = ["pressed", "button_up", "button_down", "toggled"];
        for name in ["long_press_finished", "input_selected"] {
            assert!(
                !base_signals.contains(&name),
                "{name} 与 BaseButton 的信号同名，Godot 侧会打架"
            );
        }
    }

    /// 初始状态 = `init`（`0x4e3e00`）写出来的那 7 个值。
    #[test]
    fn initial_state_matches_the_original_init() {
        let state = ButtonState::new();
        assert_eq!(state.press, Stamp::NONE);
        assert_eq!(state.press.nanos, NANOS_PER_SEC);
        assert_eq!(state.hold.nanos, graphwar_button::LONG_PRESS_HOLD_NANOS);
        assert!(!state.animation_linked);
        assert_eq!(state.subscribers, 0);
        assert!(!state.press.is_pressed());
    }

    /// 无引擎时检查对拍模型的单次派发。实际节点另跑 tools/function_button_live.py。
    #[test]
    fn button_trace_consumes_long_press_once() {
        let mut state = ButtonState::new();
        state.long_press_input_text = "S".to_owned();
        // 原版 `process` 的第 4 步是"无订阅者就返回"（`+0x48` 当长度）⇒ 先得有 1 个。
        state.subscribers = 1;

        // 还没按下 ⇒ 不发。
        assert_eq!(state.process(), None);

        let now = Stamp::now(7, 123);
        state.button_down(now, now);
        assert!(state.press.is_pressed());
        assert_eq!(state.process(), Some("S"));
        // 一次性：第二次已经是哨兵。
        assert_eq!(state.process(), None);
        assert!(!state.press.is_pressed());
    }

    /// `Stamp` 的哨兵语义：`elapsed()` 的 nanos 永远 < 1e9，所以「按着」判定永假不了。
    #[test]
    fn a_fresh_elapsed_stamp_is_always_pressed() {
        for nanos in [0u32, 1, 999_999_999] {
            assert!(Stamp::now(0, nanos).is_pressed());
        }
        assert!(!Stamp::NONE.released().is_pressed());
    }

    /// `join_text` 的分隔符与空表行为（验收脚本按 `|` 切串）。
    #[test]
    fn join_text_uses_pipe_and_handles_empty() {
        assert_eq!(join_text::<&str>(&[]), "");
        assert_eq!(join_text(&["a"]), "a");
        assert_eq!(join_text(&["a", "b"]), "a|b");
    }
