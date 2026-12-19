# [graphwar_game_state_manager](graphwar_game_state_manager.md) · Part 2

### `L3289–L3298` — fn request_change_team_flips_the_player_colors_him_and_flips_his_soldiers()
- Scope: `mod gap_f3_tests`

```rust
/// `request_change_team`（`0x473e50`）：**玩家翻面 + 换队色 + 名下士兵跟着翻面**，
/// 队字节 = 2（没分队）时**整条函数什么都不做**。
///
/// 期望值来源（逐条指到指令）：
/// * `0x473e5e cmp byte [rdi+0x120], 1` + `jne` ⇒ 只在 `GameState::Setup` 里换边；
/// * `0x473eb7 cmp al,2` + `0x473eb9 je` ⇒ 查不到队（字节 2）直接收尾 ⇒ 一条事件都不发；
/// * `0x473ecf xor al,1` + `and ebp,1` ⇒ 队字节 **0 ↔ 1 翻转**；
/// * 事件顺序 = `add_to_team`(0x473ee8) → `add_team_color`(0x473f29) → 循环 `add_to_team`
///   (0x474002) ⇒ `24(玩家) → 61(玩家) → 24(士兵)×N`；
/// * `0x473fb6` 收的 key 是 `&player_id`（`[rsp+0x2c] = r14d`）⇒ 只有**该玩家名下**的士兵。
```

### `L3321` — `mod gap_f3_tests > fn request_change_team_flips_the_player_colors_him_and_flips_his_soldiers()`

```rust
// 0x473eb9 找不到队伍时，连颜色和士兵管理器也没有借用。
```

### `L3349–L3352` — fn the_two_change_tables_are_the_little_endian_bytes_of_the_two_immediates()
- Scope: `mod gap_f3_tests`

```rust
/// 换档表本身钉死（`0x02010003` / `0x0504030201` 两个立即数的**逐字节展开**）。
///
/// 这条是 §139 表里"立即数 ⇒ 表"的独立复算：即使函数的调用形态变了，
/// 表错了这条也会红。
```

### `L3355` — `mod gap_f3_tests > fn the_two_change_tables_are_the_little_endian_bytes_of_the_two_immediates()`

```rust
// 0x0201_0003 的 LE 字节 = [0x03, 0x00, 0x01, 0x02]
```

### `L3358–L3359` — `mod gap_f3_tests > fn the_two_change_tables_are_the_little_endian_bytes_of_the_two_immediates()`

```rust
// 0x05_0403_0201 的 LE 字节 = [0x01, 0x02, 0x03, 0x04, 0x05, 0x00]
// （立即数只有 5 个非 0 字节 ⇒ 第 6 次 `shr` 读到的是 0 = Timer30s）
```

### `L3365–L3368` — mod f3_boundary_tests

```rust
/// T111 落码的 4 条 F3 边界函数的单测。
///
/// **期望值来源**（每条都写在断言旁）：全部是反汇编里的立即数 / 表偏移 / 分支形状，
/// 没有一条来自我方输出（`fixtures/f3_boundary_plan.txt` §1 第 4 条）。
```

### `L3390` — `mod f3_boundary_tests > fn remove_all_players_emits_one_entity_removed_per_player()`

```rust
// 3 个玩家 ⇒ 3 条（循环形状），且判别值都是 14
```

### `L3393` — `mod f3_boundary_tests > fn remove_all_players_emits_one_entity_removed_per_player()`

```rust
// `+0x90` 那张 `Vec<u32>` 也推进了 3 条（`0x473879..0x4738a4` 的 push）
```

### `L3399` — `mod f3_boundary_tests > fn remove_all_players_emits_one_entity_removed_per_player()`

```rust
// 空表 ⇒ 收集长度 0 ⇒ `0x473857 je 0x4738e7` 跳过整段循环（一条都不发）
```

### `L3406–L3412` — fn remove_soldier_from_player_emits_only_the_last_owned_soldier()
- Scope: `mod f3_boundary_tests`

```rust
/// `remove_soldier_from_player`（`0x476830`）：**只播最后一条**，且收集为空时一条不发。
///
/// 期望值来源：
/// * `0x4768e3 ebp = [r14 + rax*4 - 4]` ⇒ 取**末**元素（不是第一个、不是全部）；
/// * `0x4768d9 test rax,rax / je 0x476958` ⇒ 收集长度 0 时整段跳过；
/// * `0x476948` 只有**一处** `add_event`（`call [slot 0x9bac80]`），中间无循环
///   （`0x4768d0`–`0x476953` 是直线代码）⇒ 报文条数 ≤ 1。
```

### `L3441–L3445` — fn set_player_num_soldiers_is_setup_gated_and_counts_both_directions()
- Scope: `mod f3_boundary_tests`

```rust
/// `set_player_num_soldiers`（`0x476320`）：闸门是**状态 1 = Setup**，两个方向都要对。
///
/// 期望值来源：`0x47632e cmpb $0x1,[rdi+0x120] / jne 0x476453` ⇒ 非 Setup 直接 ret；
/// `0x4763fb cmp r12,r15 / jae` + `0x476403 r13 = want - have` ⇒ 加的次数 = `want − have`；
/// `0x476421 sub r12,r15 / jbe` ⇒ 删的次数 = `have − want`。
```

### `L3473` — `mod f3_boundary_tests > fn set_player_num_soldiers_is_setup_gated_and_counts_both_directions()`

```rust
// 借用冲突可以捕捉非 Setup 时过早读取士兵表。
```

### `L3485–L3493` — fn request_remove_player_bans_only_non_leaders_and_always_announces()
- Scope: `mod f3_boundary_tests`

```rust
/// `request_remove_player`（`0x475590`）：tag 72 只在"找到 ∧ 不是 leader"时发，
/// tag 14 **无条件**发。
///
/// 期望值来源：
/// * `0x475764 test dl,cl / je 0x4757a8` ⇒ 72 是**条件**发的（dl = 找到，cl = conn ≠ min）；
/// * `0x47572c cmovb` 扫的是**最小值** ⇒ leader = 连接 id 最小者；
/// * `0x47578f lea rax,[r12+0x49]` ⇒ 72（`0x7fffffffffffffff + 0x49 = 0x8000000000000048`）；
/// * `0x475786/0x47578a` 载荷 = **两个 u32**（`+0x18`/`+0x1c`），顺序 = (自己的 conn, 最小的 conn)；
/// * `0x4757f8 add r12,0xf` ⇒ 14 且这条在 `0x4757a8` 之后**无条件**执行。
```

### `L3527–L3533` — fn room_with_players(n: u32) -> crate::graphwar_game_client::GraphwarGameClient
- Scope: `mod f3_boundary_tests`

```rust
/// `handle_new_connection_event`（`0x477140`）的三条分支 + 10 人闸门。
///
/// 期望值来源**全部是反汇编**，不是我方输出：
/// * `0x477283 lea rax,[r15+0x1e]`（r15 = `0x8000000000000000`）⇒ tag `0x1e` = 30 `GameStateInfo`；
/// * `0x4772d0 add r15,0x1d` ⇒ tag `0x1d` = 29 `GameNameInfo`；
/// * `0x4771a6 add r15,6` ⇒ tag `6` = `ConnectionRemoved`；
/// * `0x477253 cmp rcx,0xa / jae` ⇒ **`>= 10` 才跳过**，所以 9 人必须要发。
```

### `L3564` — `mod f3_boundary_tests > fn new_connection_in_setup_locked_is_rejected()`

```rust
// The rejection path must work even without a module container.
```

### `L3660` — fn setup_and_start_game_needs_both_teams_and_an_empty_removal_table()
- Scope: `mod f3_boundary_tests`

```rust
/// tools/start_conditions.py 在生成地形入口停止。两侧均实际遍历士兵和靶子。
```

### `L3709` — fn setup_and_start_game_requires_live_modules()
- Scope: `mod f3_boundary_tests`

```rust
/// 原版 0x4748ea / 0x4748f7 / 0x474906 为容器查找失败的 panic 臂。
```
