    use super::*;

    #[test]
    fn slot_offsets_are_the_five_fields() {
        assert_eq!(
            SoundSlot::ALL.map(|s| s.offset()),
            [0x80, 0x90, 0xa0, 0xb0, 0xc0]
        );
        for w in SoundSlot::ALL.windows(2) {
            assert_eq!(w[1].offset() - w[0].offset(), SoundSlot::STRIDE);
        }
    }

    #[test]
    fn queue_element_is_24_bytes() {
        assert_eq!(EffectAudioData::SIZE, 0x18);
        assert_eq!(
            core::mem::size_of::<u32>() + core::mem::size_of::<bool>(),
            5
        );
    }

    #[test]
    fn kind_to_slot_matches_the_four_arms() {
        assert_eq!(slot_for_effect_kind(0), SoundSlot::Explosion);
        assert_eq!(slot_for_effect_kind(1), SoundSlot::Squash);
        assert_eq!(slot_for_effect_kind(2), SoundSlot::Spark);
        assert_eq!(slot_for_effect_kind(3), SoundSlot::Spark);
        assert_eq!(slot_for_effect_kind(255), SoundSlot::Spark);
    }

    /// `effect_info_event`（x86 `0x4bf090`）的跳表 4 臂：`0→+0x80 / 1→+0x90 / 2→+0xa0 / 3→+0xa0`。
    ///
    /// 期望值来自 `0x1c27bc` 的 int32 表项（`idx0→0x4bf0cc`、`idx1→0x4bf14e`、
    /// `idx2→0x4bf0fb`、`idx3→0x4bf11f`）与每条臂的 `lea rdi,[rbx+slot]` 立即数。
    #[test]
    fn effect_info_event_uses_the_four_arm_jump_table() {
        let mut a = GraphwarAudioControl::default();
        assert_eq!(a.effect_info_event(0, 7).slot.offset(), 0x80);
        assert_eq!(a.effect_info_event(1, 8).slot.offset(), 0x90);
        assert_eq!(a.effect_info_event(2, 9).slot.offset(), 0xa0);
        assert_eq!(a.effect_info_event(3, 10).slot.offset(), 0xa0);
        assert_eq!(a.pending(), 4);
        // 值字段原样带入（`0x4bf192 mov r9d,[r14+0x1c]`）。
        assert_eq!(a.queue[0].value, 7);
        assert_eq!(a.queue[3].value, 10);
        // 三个特效槽的音量都是 -15.0 dB（`0x4bf199 movss xmm0,[0x1bb818]`）。
        assert_eq!(a.queue[0].volume_db(), -15.0);
        assert_eq!(a.queue[1].volume_db(), -15.0);
        assert_eq!(a.queue[2].volume_db(), -15.0);
    }

    /// `game_state_event`（x86 `0x4bef20`）：**只有** `state == 1` 才清空队列（`0x4bef38 cmp byte[rsi+8],1`）。
    #[test]
    fn game_state_event_clears_only_on_state_one() {
        let mut a = GraphwarAudioControl::default();
        a.effect_info_event(0, 1);
        a.effect_info_event(2, 2);
        assert_eq!(a.game_state_event(0), 0, "state 0 不动队列");
        assert_eq!(a.pending(), 2);
        assert_eq!(a.game_state_event(2), 0, "state 2 也不动");
        assert_eq!(a.pending(), 2);
        assert_eq!(
            a.game_state_event(GAME_STATE_CLEAR),
            2,
            "state 1 清空并返回条数"
        );
        assert_eq!(a.pending(), 0);
    }
