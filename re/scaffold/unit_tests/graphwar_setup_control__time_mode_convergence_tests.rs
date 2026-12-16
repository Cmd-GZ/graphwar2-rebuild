    use super::*;
    use crate::graphwar_mode_manager::TimeMode as CanonicalTimeMode;

    /// **唯一定义**：本模块的 `TimeMode` 就是规范位置那一个类型（不是另一份）。
    /// 这条用类型同一性钉住 —— 若有人再复制一份定义，本断言会编译失败（不是运行失败）。
    #[test]
    fn time_mode_is_the_canonical_type() {
        fn same_type<T>(_: T, _: T) {}
        same_type(TimeMode::Timer1m, CanonicalTimeMode::Timer1m);
        // 判别值逐项（E6 读数，`逐位`）：Timer30s=0 … TimerInf=5。
        assert_eq!(TimeMode::Timer30s as u8, 0);
        assert_eq!(TimeMode::Timer1m as u8, 1);
        assert_eq!(TimeMode::Timer2m as u8, 2);
        assert_eq!(TimeMode::Timer3m as u8, 3);
        assert_eq!(TimeMode::Timer5m as u8, 4);
        assert_eq!(TimeMode::TimerInf as u8, 5);
    }

    /// `#[repr(u8)]` 由规范位置提供（**被删的那份没有它**，收敛顺带补上）：
    /// 线上判别值是 1 字节，`repr` 显式化后尺寸必须是 1。
    #[test]
    fn time_mode_is_one_byte_wide() {
        assert_eq!(core::mem::size_of::<TimeMode>(), 1);
        // enum 的 align 也就是 1（`repr(u8)`）。
        assert_eq!(core::mem::align_of::<TimeMode>(), 1);
    }

    /// `ALL` 的元素与顺序 = 判别值升序（= 点击循环顺序，`docs/16` §2.1.5 的推断）。
    #[test]
    fn time_mode_all_is_the_discriminant_order() {
        assert_eq!(TimeMode::ALL.len(), 6);
        for (i, mode) in TimeMode::ALL.iter().enumerate() {
            assert_eq!(*mode as u8, i as u8, "ALL[{i}] 的判别值必须是 {i}");
            assert_eq!(TimeMode::from_u8(i as u8), Some(*mode));
            assert_eq!(mode.as_u8(), i as u8);
        }
        // 越界判别值：原版 `match` 没有别的分支 ⇒ `None`。
        assert_eq!(TimeMode::from_u8(6), None);
        assert_eq!(TimeMode::from_u8(255), None);
        // `ALL` 与 `ALL_TIME_MODES` 是同一张表（收敛后只留一处数据）。
        assert_eq!(TimeMode::ALL, ALL_TIME_MODES);
    }

    /// 名字表（`.data.rel.ro`，`0x9627a0` 起）↔ 规范位置 `as_str()` 逐项相等。
    /// 这条把「表是证据」和「match 是真值」两边钉在一起：谁改了都能被发现。
    #[test]
    fn time_mode_name_table_matches_the_canonical_impl() {
        assert_eq!(MODE_NAME_TABLE.len(), 12);
        for (i, mode) in TimeMode::ALL.iter().enumerate() {
            assert_eq!(mode.name(), mode.as_str(), "name() 必须转发到 as_str()");
            assert_eq!(
                MODE_NAME_TABLE[6 + i],
                mode.as_str(),
                "名字表第 {} 项与 as_str() 不等",
                6 + i
            );
            // 反方向：线上名字 → 变体（serde 的 visit_str 口径，未知名字 ⇒ None）。
            assert_eq!(TimeMode::from_str(mode.as_str()), Some(*mode));
        }
        assert_eq!(TimeMode::from_str("Timer1m"), Some(TimeMode::Timer1m));
        assert_eq!(TimeMode::from_str("Timers1m"), None, "旧错字必须仍被拒");
        assert_eq!(TimeMode::from_str("timer1m"), None, "大小写敏感");
    }

    /// 图标表（`0x4c9190`，**逐位**）↔ 规范位置 `icon()` 逐项相等。
    #[test]
    fn time_mode_icon_table_matches_the_canonical_impl() {
        assert_eq!(TIME_MODE_ICONS.len(), 6);
        for (i, mode) in TimeMode::ALL.iter().enumerate() {
            assert_eq!(mode.icon_path(), mode.icon(), "icon_path() 必须转发到 icon()");
            assert_eq!(TIME_MODE_ICONS[i], mode.icon_path());
        }
        assert_eq!(TimeMode::TimerInf.icon_path(), "res://turn_inf.svg");
    }

    /// 时长 ↔ `seconds()`；标签 = 时长 − 1（`docs/16` §2.1.10 真帧：3 分钟档 `02:59`）。
    #[test]
    fn time_mode_duration_forwards_to_the_canonical_impl() {
        for mode in TimeMode::ALL {
            assert_eq!(mode.duration_secs(), mode.seconds());
        }
        assert_eq!(TimeMode::Timer30s.duration_secs(), Some(30));
        assert_eq!(TimeMode::Timer1m.duration_secs(), Some(60));
        assert_eq!(TimeMode::Timer5m.duration_secs(), Some(300));
        assert_eq!(TimeMode::TimerInf.duration_secs(), None);
        assert_eq!(TimeMode::Timer3m.initial_timer_secs(), Some(179));
        assert_eq!(TimeMode::Timer3m.timer_label().as_deref(), Some("02:59"));
        assert_eq!(TimeMode::TimerInf.timer_label(), None);
        // 关卡模式字节 → 档（21 关恒为 5 ⇒ TimerInf）。
        assert_eq!(TimeMode::from_level_byte(5), Some(TimeMode::TimerInf));
        assert_eq!(TimeMode::from_level_byte(9), None);
    }

    /// 循环：`next()`/`prev()` 互逆且走判别值序（收敛前后**逐元素相同**）。
    #[test]
    fn time_mode_cycle_is_unchanged_by_the_convergence() {
        for (i, mode) in TimeMode::ALL.iter().enumerate() {
            let next = TimeMode::ALL[(i + 1) % 6];
            let prev = TimeMode::ALL[(i + 5) % 6];
            assert_eq!(mode.next(), next);
            assert_eq!(mode.prev(), prev);
            assert_eq!(mode.next().prev(), *mode);
        }
        assert_eq!(TimeMode::TimerInf.next(), TimeMode::Timer30s);
        assert_eq!(TimeMode::Timer30s.prev(), TimeMode::TimerInf);
    }

    /// 默认值来自规范位置（`#[default] Timer30s`）；房间初值仍是 `Timer1m`（观测）。
    #[test]
    fn time_mode_default_and_room_default_are_distinct_and_pinned() {
        assert_eq!(TimeMode::default(), TimeMode::Timer30s);
        assert_eq!(ROOM_DEFAULT_OPTIONS.time, TimeMode::Timer1m);
    }
