    use super::*;
    use crate::_scaffold::offline_game_rules::{LevelRules, MatchState, TARGET_TEAM};
    use crate::_scaffold::re_meta::graphwar_play_screen_control::PANIC_LOCATION;

    #[test]
    fn play_mode_shows_only_play_widgets() {
        let m = UiMode::Play;
        assert_eq!(m.flag_of("LeftButtonGrid"), Some(true));
        assert_eq!(m.flag_of("RightButtonGrid"), Some(true));
        assert_eq!(m.flag_of("FireContainer"), Some(true));
        assert_eq!(m.flag_of("LeftReplaysButtonsGrid"), Some(false));
        assert_eq!(m.flag_of("RightReplaysButtonsGrid"), Some(false));
        assert_eq!(m.flag_of("NoSuchNode"), None);
    }

    #[test]
    fn subscribed_set_is_exactly_two() {
        assert_eq!(subscribed_remote_events(), vec!["function_fire_event", "function_info_event"]);
        assert!(!SUBSCRIBED_SIGNALS.contains(&"function_active_event"));
        assert!(!SUBSCRIBED_SIGNALS.contains(&"function_points_event"));
    }

    #[test]
    fn panic_location_matches_binary_string() {
        assert_eq!(PANIC_LOCATION.0, "src/graphwar_play_screen_control.rs");
        assert_eq!(PANIC_LOCATION.1, 561);
    }

    // ---- 5. 胜负判定 ----------------------------------------------------

    /// `docs/118` §7.1 的四关：0（1 靶/无上限）、6（2 靶/上限 6）、7（1 靶/上限 1）、
    /// 5（有 Bot/无靶子/无上限）。分类与上限都来自 `graphwar_level_manager::SETUPS`。
    #[test]
    fn campaign_rules_match_level_table() {
        let r0 = LevelRules::for_campaign(1, false, 0, 0, 0);
        assert_eq!(r0.kind_name(), "targets");
        assert_eq!(r0.targets_planned, 1);
        assert_eq!(r0.turn_limit, 0);
        let r6 = LevelRules::for_campaign(2, false, 6, 6, 0);
        assert_eq!(r6.kind_name(), "targets");
        assert_eq!(r6.turn_limit, 6);
        let r7 = LevelRules::for_campaign(1, false, 1, 7, 0);
        assert_eq!(r7.kind_name(), "targets");
        assert_eq!(r7.turn_limit, 1);
        let r5 = LevelRules::for_campaign(0, true, 0, 5, 0);
        assert_eq!(r5.kind_name(), "versus");
        assert_eq!(LevelRules::for_match(true, true, 0, 0).kind_name(), "both");
    }

    /// 打靶关：靶子全清 ⇒ 人类通关（`0x475a88`：Team2 没有活实体）。
    #[test]
    fn targets_cleared_wins() {
        let r = LevelRules::for_campaign(1, false, 0, 0, 0);
        let v = r.evaluate(&MatchState {
            alive_team0: 1,
            teams_present: vec![0],
            targets_total: 1,
            targets_alive: 0,
            turns_used: 1,
            ..Default::default()
        });
        assert!(v.over && v.human_won);
        assert_eq!(v.reason, "targets_cleared");
        // 靶子还在、没到上限 ⇒ 继续（旧实现这里判人类胜，是 bug）
        let v = r.evaluate(&MatchState {
            alive_team0: 1,
            teams_present: vec![0],
            targets_total: 1,
            targets_alive: 1,
            turns_used: 3,
            ..Default::default()
        });
        assert!(!v.over);
        assert_eq!(v.reason, "playing");
    }

    /// 第 8 关（index 7）：上限 1 用尽 ⇒ 判负，胜方 = Team2（`0x475a64` + 胜方字节写死 1）。
    #[test]
    fn turn_limit_loses_with_team2() {
        let r = LevelRules::for_campaign(1, false, 1, 7, 0);
        let v = r.evaluate(&MatchState {
            alive_team0: 1,
            teams_present: vec![0],
            targets_total: 1,
            targets_alive: 1,
            turns_used: 1,
            ..Default::default()
        });
        assert!(v.over && !v.human_won);
        assert_eq!(v.reason, "turn_limit");
        assert_eq!(v.winner_team, 1);
    }

    /// 对战关：对方全灭 ⇒ 通关；我方全灭 ⇒ 失败（`docs/84`：45/45 实测）。
    #[test]
    fn versus_wipes() {
        let r = LevelRules::for_versus(0);
        let v = r.evaluate(&MatchState {
            alive_team0: 2,
            alive_team1: 0,
            teams_present: vec![0, 1],
            turns_used: 3,
            ..Default::default()
        });
        assert!(v.over && v.human_won);
        assert_eq!(v.reason, "enemy_wiped");
        assert_eq!(v.winner_team, 0);
        let v = r.evaluate(&MatchState {
            alive_team0: 0,
            alive_team1: 1,
            teams_present: vec![0, 1],
            turns_used: 3,
            ..Default::default()
        });
        assert!(v.over && !v.human_won);
        assert_eq!(v.reason, "own_wiped");
        assert_eq!(v.winner_team, 1);
    }

    /// 双方都不在场（回放模式没有玩家表）⇒ **判不了**，不能像旧实现那样"0 == 0 ⇒ 有人赢"。
    #[test]
    fn no_verdict_when_nobody_present() {
        let r = LevelRules::for_versus(0);
        let v = r.evaluate(&MatchState { teams_present: vec![], ..Default::default() });
        assert!(!v.over);
        assert_eq!(v.reason, "no_verdict");
    }

    /// 胜方字节 = 真值 `0x478133`–`0x478236` 那张表，本层**没有**第二份实现。
    #[test]
    fn winner_byte_table_is_the_binary_one() {
        use crate::_scaffold::turnstate::winner_byte;
        assert_eq!(winner_byte(false, false, false), 2);
        assert_eq!(winner_byte(false, true, false), 1);
        assert_eq!(winner_byte(true, false, false), 0);
        // 两边都还有人：设过上限 ⇒ Team2（`adc al,1` 那条），否则没人赢。
        assert_eq!(winner_byte(true, true, false), 2);
        assert_eq!(winner_byte(true, true, true), 1);
        // 同一发把两边都清空 ⇒ 字节 2，人类判负（真值里没有样本，`docs/150` §6）。
        let r = LevelRules::for_versus(0);
        let v = r.evaluate(&MatchState {
            alive_team0: 0,
            alive_team1: 0,
            teams_present: vec![0, 1],
            ..Default::default()
        });
        assert!(v.over && !v.human_won);
        assert_eq!(v.reason, "mutual_wipe");
    }

    /// 靶子算 **Team2** 的存活实体（`docs/150` §Q1）⇒ "靶子全清" 与 "Team2 全灭" 是同一条。
    #[test]
    fn targets_count_as_team2_survivors() {
        let st = MatchState {
            alive_team0: 1,
            teams_present: vec![0],
            targets_total: 3,
            targets_alive: 2,
            ..Default::default()
        };
        assert_eq!(st.survivors_of(TARGET_TEAM), 2);
        assert_eq!(st.survivors_of(0), 1);
        // 只有靶子的关：`teams_present` 里没有 Team2，但判据会把它加进来。
        let r = LevelRules::for_campaign(3, false, 0, 8, 0);
        let v = r.evaluate(&st);
        assert!(!v.over);
    }
