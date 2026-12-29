    use crate::_scaffold::re_meta::graphwar_root_node::{field, permissions_result, save_level};
    use crate::graphwar_root_node::*;

    /// 哨兵 = `0x3afd06 lea rax,[r15+1]`（r15 = `0x3afcfc movabs 0x7fffffffffffffff`）。
    #[test]
    fn sentinel_is_i64_max_plus_one() {
        assert_eq!(save_level::LEVEL_KEY_SENTINEL, 0x8000_0000_0000_0000);
        assert_eq!(save_level::LEVEL_KEY_SENTINEL, i64::MAX as u64 + 1);
        assert_eq!(save_level::LEVEL_KEY_SENTINEL.to_le_bytes(), [0, 0, 0, 0, 0, 0, 0, 0x80]);
    }

    /// 常数 = 指令里的立即数本体（不是从本实现反推的）。
    #[test]
    fn constants_are_the_instruction_immediates() {
        assert_eq!(save_level::REQUIRED_GAME_STATE, 6);       // 0x3afd1a cmp byte [rdi+0x1705], 6
        assert_eq!(save_level::PLAY_CONTROL, 0x1668);         // 0x3afd27 mov r14,[rbx+0x1668]
        assert_eq!(save_level::MODULE_CONTAINER, 0x238);      // 0x3afd51 mov r12,[r14+0x238]
        assert_eq!(save_level::PLAY_CONTROL_GATE, 0x1f8);     // 0x3afd43 cmp qword [r14+0x1f8],0
        assert_eq!(save_level::MODULE_FLAG, 0x137);           // 0x3afd95 movzx ebp,byte [rax+0x137]
        assert_eq!(save_level::CAMPAIGN_CONTROL, 0x16d0);     // 0x3afdb5 mov r14,[rbx+0x16d0]
        assert_eq!(save_level::LEVEL_KEY, 0xb0);              // 0x3afddb mov rsi,rbx (rbx = self+0xb0)
        assert_eq!(save_level::SAVE_WRITER, 0x41_83b0);       // 0x3afdde call 0x4183b0
        assert_eq!(permissions_result::GATE_B, 0x1703);       // 0x3b50d4 mov byte [rax+0x1703],0
        assert_eq!(permissions_result::GATE_B, field::GATE_B);
        assert_eq!(permissions_result::LOG_BUFFER, 0x16b0);   // 0x3b4ff2 mov r12,[r15+0x16b0]
        assert_eq!(permissions_result::MESSAGE_PREFIX.len(), 0x1e); // 0x1a95d0 首字节 0x1e
    }

    #[test]
    fn permissions_result_logs_and_clears_gate_b() {
        let mut log = Vec::new();
        let mut state = RootControlState::new();
        state.waiting_for_permissions = true;
        state.finish_permissions_request(|line| log.push(line), "S", &PermissionsResult {
            permission: "WRITE".to_string(),
            granted: true,
        });
        assert!(!state.waiting_for_permissions);
        assert_eq!(log, ["[S] src/graphwar_root_node.rs:861 - Request permissions returned. WRITE = true."]);
    }
