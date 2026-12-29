    use super::*;
    use crate::_scaffold::events::Event;

    #[test]
    fn new_connection_announces_the_turn_mode_once() {
        let mut tm = GraphwarTurnManager::default();
        tm.set_turn(1, 10);
        tm.set_turn(2, 11);
        tm.event_queue.borrow_mut().clear();
        tm.send_all_info_events();
        assert_eq!(
            tm.event_queue.borrow_mut().drain_entries(),
            [GraphwarEvent::TurnModeInfo(ge::TurnModeInfoEvent {
                turn_mode: TurnMode::SequentialTurns,
            })]
        );
    }

    // -- T119：`set_end_of_turn_tick`（`0x463170`）--------------------------------

    /// 有截止 tick 时：`end_of_turn_tick` = 第 2 个实参，`time_mode` 判别值 = **1**。
    ///
    /// 真值来源三条指令：`0x4631be mov [r14+0x38],esi` / `0x4631c2 mov [r14+0x3c],edx`
    /// （两个 Store 的先后与落位）+ `0x4631e0 not sil` → `0x4631e3 and sil,1` →
    /// `0x4631e7 shl sil,2` → `0x4631eb inc sil`（`sil = 1` 当且仅当 arg1 是奇数）。
    #[test]
    fn set_end_of_turn_tick_keeps_the_tick_when_timed() {
        let mut tm = GraphwarTurnManager::default();
        tm.set_end_of_turn_tick((1, 3685).into()); // Timer1m 档 + 真实报文里的那个 tick
        assert_eq!(tm.end_of_turn_payload(), (3685, 1));
        assert_eq!(tm.event_queue.borrow().len(), 1);
        assert_eq!(
            tm.event_queue.borrow_mut().drain_tags()[0],
            Event::EndOfTurnInfo,
            "tag 49（0x463212 lea rax,[r13+0x32]）"
        );
    }

    /// 无时限（第 1 个实参 = 0）时：`end_of_turn_tick` 记 **0**、`time_mode` 判别值 = **5**。
    ///
    /// 真值来源：`0x4631fe cmp byte ptr [r14+0x38],0` + `0x463203 je 0x463209` ——
    /// 第一格为 0 时**跳过** `0x463205 mov eax,dword ptr [r14+0x3c]`，于是 payload 的 u32
    /// 保持 0。这与线上真报文 `EndOfTurnInfo{end_of_turn_tick:0, time_mode:"TimerInf"}`
    /// 的样本一致（`src/_scaffold/protocol.rs` 的 `emit_end_of_turn` 用例）。
    #[test]
    fn set_end_of_turn_tick_zeroes_the_tick_when_untimed() {
        let mut tm = GraphwarTurnManager::default();
        tm.set_end_of_turn_tick((0, 3685).into());
        assert_eq!(
            tm.end_of_turn_payload(),
            (0, 5),
            "无限时 ⇒ tick 记 0、判别值 5"
        );
        assert_eq!(
            tm.event_queue.borrow_mut().drain_tags()[0],
            Event::EndOfTurnInfo
        );
    }

    /// 非标准输入 2 在 0x4631fe 的低字节检查中保留 tick，
    /// 在 0x4631e0 的最低位检查中产生 TimerInf。3 也保留 tick，产生 Timer1m。
    #[test]
    fn untimed_turn_retains_the_previous_tick_but_publishes_zero() {
        let tm = GraphwarTurnManager::default();
        {
            let mut data = tm.data.lock().unwrap();
            data.start_timer(85, crate::graphwar_mode_manager::TimeMode::Timer1m);
            data.start_timer(90, crate::graphwar_mode_manager::TimeMode::TimerInf);
        }
        assert_eq!(tm.get_end_of_turn_tick().words(), (0, 3685));
        assert_eq!(tm.deadline_words(), tm.get_end_of_turn_tick().words());
        assert_eq!(tm.panel_deadline(), None);
        assert_eq!(tm.server_deadline(), None);
        assert_eq!(tm.end_of_turn_payload(), (0, 5));
    }

    #[test]
    fn set_end_of_turn_tick_uses_the_low_bit_for_the_mode_but_byte_zero_for_the_tick() {
        let mut tm = GraphwarTurnManager::default();
        tm.set_end_of_turn_tick((2, 100).into());
        assert_eq!(tm.get_end_of_turn_tick().words(), (2, 100));
        assert_eq!(tm.deadline_words(), tm.get_end_of_turn_tick().words());
        assert_eq!(
            tm.end_of_turn_payload(),
            (100, 5),
            "偶 ⇒ 判别值 5，但第 1 格非 0 ⇒ tick 保留"
        );
        assert_eq!(tm.server_deadline(), None);
        tm.set_end_of_turn_tick((3, 200).into());
        assert_eq!(tm.get_end_of_turn_tick().words(), (3, 200));
        assert_eq!(tm.deadline_words(), tm.get_end_of_turn_tick().words());
        assert_eq!(tm.panel_deadline(), Some(200));
        assert_eq!(tm.server_deadline(), None);
        assert_eq!(tm.end_of_turn_payload(), (200, 1), "奇 ⇒ 判别值 1");
        assert_eq!(tm.event_queue.borrow().len(), 2);
    }
