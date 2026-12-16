    use super::*;
    use crate::graphwar_setup_control::SetupAction;

    /// 四个模式的循环顺序 = 判别值序（`docs/16` §16：图标 id 序 = 名字表序）。
    #[test]
    fn mode_cycles_follow_the_discriminant_order() {
        let (axis, function, turns, time) = cycle_probe();
        assert_eq!(axis, AxisMode::NoAxis);
        assert_eq!(function, FunctionMode::DiffEqFunction);
        assert_eq!(turns, TurnMode::SimultaneousTurns);
        assert_eq!(time, TimeMode::Timer2m, "Timer1m +1 = Timer2m（= 按 1 次 02:59）");
    }

    /// 新建房间的四格初值（`ROOM_DEFAULT_OPTIONS`，**观测**）。
    #[test]
    fn room_defaults_are_the_observed_new_room_game_info() {
        let options = ROOM_DEFAULT_OPTIONS;
        assert_eq!(options.axis, AxisMode::EveryUnit);
        assert_eq!(options.function, FunctionMode::NormalFunction);
        assert_eq!(options.turns, TurnMode::SequentialTurns);
        assert_eq!(options.time, TimeMode::Timer1m);
        assert_eq!(
            options.names(),
            [
                "EveryUnit",
                "NormalFunction",
                "SequentialTurns",
                "Timer1m"
            ]
        );
        assert_eq!(options.timer_label().as_deref(), Some("00:59"));
        assert!(options.has_turn_clock());
    }

    /// 按 1 次 / 2 次 `TurnTimeButton` 的标签 —— `docs/16` §2.1.10 的真帧（`01:59` / `02:59`）。
    #[test]
    fn clicking_time_mode_once_and_twice_matches_the_observed_frames() {
        let once = ROOM_DEFAULT_OPTIONS.time.next();
        let twice = once.next();
        assert_eq!(once.timer_label().as_deref(), Some("01:59"));
        assert_eq!(twice.timer_label().as_deref(), Some("02:59"));
        // 六档循环回到起点，且无限档没有标签。
        assert_eq!(TimeMode::TimerInf.next(), TimeMode::Timer30s);
        assert_eq!(TimeMode::TimerInf.timer_label(), None);
    }

    /// Start 的判据：**两队都有人**才真开始；只有一个队是静默无操作（**观测**）。
    #[test]
    fn start_is_silent_until_both_teams_have_someone() {
        assert!(!setup::can_start(&[]));
        let one_team = [PlayerEntry::human("A", Team::One, 1)];
        assert!(!setup::can_start(&one_team));
        assert_eq!(setup::start_action(&one_team), SetupAction::SilentNoOp);

        let both = [
            PlayerEntry::human("A", Team::One, 2),
            PlayerEntry::bot(3, "Deep Blue", Team::Two, 2),
        ];
        assert!(setup::can_start(&both));
        assert_eq!(setup::start_action(&both), SetupAction::StartMatch);
    }

    /// 士兵数饱和在 5 / 0（5 个槽是观测；"到 5 不再涨"是推断）。
    #[test]
    fn soldier_count_saturates_at_five_and_zero() {
        let mut entry = PlayerEntry::human("A", Team::One, 5);
        assert!(!entry.add_soldier());
        assert_eq!(entry.soldiers, 5);
        for _ in 0..5 {
            assert!(entry.remove_soldier());
        }
        assert!(!entry.remove_soldier());
        assert_eq!(entry.soldiers, 0);
        assert_eq!(entry.soldier_slots().len(), 5);
    }

    /// 11 个 `get_node` 名字里只建了 3 个替身 —— 这个"子集"关系要钉住。
    #[test]
    fn stub_nodes_are_a_subset_of_the_original_get_node_names() {
        for name in STUB_NODE_NAMES {
            assert!(
                ALL_GET_NODE_NAMES.contains(&name),
                "{name} 不在原版 11 个 get_node 名字里"
            );
        }
        assert_eq!(ALL_GET_NODE_NAMES.len(), 11);
        assert_eq!(STUB_NODE_NAMES.len(), 3);
    }

    /// `team_of` 的映射（`0`/其它 → 一队，`2` → 二队）。
    #[test]
    fn team_of_maps_two_to_team_two() {
        assert_eq!(team_of(0), Team::One);
        assert_eq!(team_of(1), Team::One);
        assert_eq!(team_of(2), Team::Two);
    }
