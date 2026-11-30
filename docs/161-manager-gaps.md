# 161 · 22 个 Manager 槽位接线台账与剩余缺口

`GraphwarGameClient::new`（x86 `0x517690`）在模块容器中按固定顺序注册 **22 个 manager**。本篇记录这 22 个槽位的当前接线档位、原版指令级订阅/发布依据，以及唯一尚未升档的 `GraphwarGameStateManager` 所缺的具体处理器行为。

- 槽位注册顺序与全模块清单见 [`02-module-map.md`](02-module-map.md)
- 代码实现位于 `src/_scaffold/root_wiring.rs`，运行时验证脚本位于 `client/tools/assemble_check.gd`
- 地址统一为 **ELF vaddr**（Ghidra 地址 = ELF vaddr + `0x100000`）。

---

## 1. 当前档位分布与判定标准

**现状：19 `wired` / 2 `layout` / 1 `assembled` / 0 `stub`（合计 22）**

四个档位在 `src/_scaffold/root_wiring.rs` 与 `client/tools/assemble_check.gd` 中受编译期与运行时双向约束：
- **`wired`（19 槽）**：已接入模块容器 + 订阅与发布双方向均已指到原版指令 + 具备 `interaction_selftest` 最小交互断言；
- **`layout`（2 槽）**：已完成内存布局与结构体对齐复原，不涉及完整事件总线交互；
- **`assembled`（1 槽）**：已装入我方复原类型，但事件处理行为尚未完整实现（仅余 **#7 `GraphwarGameStateManager`**）；
- **`stub`（0 槽）**：占位空壳，已清零。

### 机械指令判据（全仓唯一 GOT 槽）

| 方向 | 判据 | 全仓分布 |
|---|---|---|
| 订阅 | `lea rsi, '<event_name>'` + `mov edx, <len>` + `call [0x9bac88]`（addend `0x3d38f0` = `subscribe_to_event`） | 66 处调用，分布于 24 个函数，覆盖 20 种事件名 |
| 处理器 | `lea r8, <闭包槽>` → 槽 `+0x20` addend = 跳板 → 目标处理器 | — |
| 发布 | `call [0x9bac80]`（addend `0x3d3530` = `add_event`）+ tag word `0x8000_0000_0000_00NN` | 222 处调用，分布于 113 个函数 |

注：`graphwar_game_recorder` 走独立注册口 `0x3d4fa0`，不经过 `0x9bac88`。

---

## 2. 重点 9 槽指令级订阅/发布台账

以下 9 槽曾集体处于 `assembled` 态，现已有 **8 槽升为 `wired`**，仅余 #7 `GraphwarGameStateManager`：

| 槽号 | Manager（大小） | 状态 | 原版 `new`（x86 / arm64） | 订阅（x86 调用点 → 处理器） | 发布（x86 `add_event` 点） | 关键指令与布局结论 |
|---:|---|---|---|---|---|---|
| 3 | `GraphwarLocalPlayerManager` (64 B) | `wired` | 内联进 `0x517690` / `0x409eac` | `connected_to_server`(7) `0x5179d4→0x51a570`；`player_info`(13) `0x517a27→0x519f40`；`entity_removed`(14) `0x517a77→0x51a610` | `0x519f40` 发 59/50/52/54/66（基址 `isize::MAX` `0x519f4e`）；`0x51a570` 发 **8**（`0x51a5bb`） | `+0x20` = 自句柄、`+0x30` = 模块容器弱句柄；5 连发受 5 道门保护，第 5 道门查 `ComputerPlayerManager` Bot 表命中则跳过 |
| 5 | `GraphwarSoldierManager` (72 B) | `wired` | `0x455760` / `0x49d590` | `new_connection`(5) `0x4557e5→0x455570`；`entity_removed`(14) `0x455836→0x4556d0` | `SoldierInfo`(15) `@0x455616` & `@0x474ba5`（内联进 `add_soldier_to_player` `0x474a10`）；级联 `EntityRemoved`(14) `@0x444fd0` | `+0x10` 为 `RefCell` 借用字（非 Mutex）；键值极性确认为 `soldier_id → owner_id` |
| 7 | **`GraphwarGameStateManager`** (296 B) | **`assembled`** | `0x477bc0`（虚调槽 `0x9bbce8`）/ `0x4ade6c` | **7 条**：`tick`(0) `0x470840`、`new_connection`(5) `0x477140`、`entity_removed`(14) `0x476a20`、`connection_removed`(6) `0x477540`、`function_points`(37) `0x4758b0`、`skin_graphics_info`(51) `0x4741a0`、`chat_message`(71) `0x473d00` | 7 处理器体内共 10 处 `add_event`（tick 1 / new_conn 4 / entity_rem 1 / conn_rem 2 / fn_pts 1 / skin 1 / chat 0） | 见 §3：3 个处理器已移至 `src/graphwar_game_state_manager.rs`，其余 4 个处理器我方尚无行为实现 |
| 16 | `GraphwarGraphicsManager` (168 B) | `wired` | `0x469390` / `0x49e394` | `new_connection`(5) `0x469415→0x468d80`；`entity_removed`(14) `0x469466→0x469220` | setter 发 51/53/55；重播 `0x468d80` 发 51(`0x468e93`) / 53(`0x468ef8 +2`) / 55(`0x469035 \|4`) | 168 B = `0x18` 头（自句柄 / 通道 / 容器 Weak）+ 3×`0x30` 哈希表，无尾部空洞 |
| 18 | `GraphwarComputerPlayerManager` (72 B) | `wired` | `0x47a720` / `0x4b02a4` | `tick`(0) `0x4785f0`、`turn_info`(43) `0x479520`、`entity_removed`(14) `0x47a520` | `add_computer_player`（`0x478fc0`）发 59/50/52/54/66 | Bot 表键为 `player_id`（非 `connection_id`）；`BotData` 状态仅 `3`（空闲）↔ `1`（后台思考中），收尾 panic 为 `"Failed to join computer player thread."` |
| 19 | `FunctionHistoryRecorder` (48 B) | `wired` | `0x3f10a0` / `0x49d9a0` | `function_info_event`(35) `0x3f115a→0x3f0e40`（判别值闸 35） | **0 条**（只收不发） | 48 B = `Vec` 三字 + `0x18` 头；已裁定订阅 tag 35（非 33，`function_fire_event` 无订阅者） |
| 20 | `GraphwarNameManager` (72 B) | `wired` | `0x519100` / `0x40af68` | `new_connection`(5) `0x519209→0x518f10`；`entity_removed`(14) `0x519255→0x519030` | `NameInfo`(60) `@0x518fe5` / `@0x5193e8` | 盒大小 `0x60`（RcInner 16 + RefCell 80），`+0x38` 起 16 B 为 `RandomState`，72 B 无空洞 |
| 21 | `GraphwarColorManager` (120 B) | `wired` | `0x465620` / `0x49cbe8` | `new_connection`(5) `0x4656a5→0x465460`；`entity_removed`(14) `0x4656f6→0x465570` | `ColorInfo`(61) `@0x464fb6` / `@0x465517` | 120 B = `0x18` 头（`+0x10` 容器 Weak，本模块零读点）+ `0x30` 占用表 + `0x30` 队池表 |
| 22 | `GraphwarRankManager` (72 B) | `wired` | `0x454f30` / `0x498d2c` | `new_connection`(5) `0x454fb5→0x454d80`；`entity_removed`(14) `0x455006→0x454e80` | `RankInfo`(67) `@0x454e35` / `@0x45511f` | 单张表 `+0x18` + hasher `+0x38`；载荷 3 dword 为 `Option<u32>` + `player_id` |

---

## 3. 唯一余留 `assembled`：`GraphwarGameStateManager`（#7）

`src/graphwar_game_state_manager.rs` 已建立事件订阅表 `SUBSCRIBED_EVENTS[7]` 与 `GsmEvents` 发件箱，并从 `src/game.rs` 迁入了 3 个已有实现的处理器：
- `handle_tick`（`0x470840`）
- `handle_graphics_info`（`0x4741a0` → `Match::note_skin_graphics`）
- `handle_entity_removed`（`0x476a20`）

**尚未升档的原因**是其余 **4 个订阅处理器我方尚无行为实现**：

| 处理器 | 原版地址 | 原版行为摘要 | 缺失原因 |
|---|---|---|---|
| `handle_new_connection` | `0x477140` | 校验 tag 5，按状态位 `[+0x120]==1` / `[+0x11e]` 重播 4 条局面事件（含 `GameStateInfo` tag 30） | `Match` 尚未实现新连接重播入口及对应状态位（4 条载荷中 2 条待逐字节解） |
| `handle_connection_removed` | `0x477540` | 清理断线连接表项，必要时调用 `execute_results`（`0x472470`）并发 2 条事件 | `Match` 未维护连接 → 实体映射 |
| `handle_function_points` | `0x4758b0` | 转发 1 条事件 | 当前函数收集阶段位于 `graphwar_game_server`，不在 `Match` 内 |
| `handle_chat_message` | `0x473d00` | 转发聊天事件（体内 0 处 `add_event`） | 聊天目前位于 `_scaffold/graphwar_setup_class`，未接入本模块 |

---

## 4. 不阻塞升档的零星遗留项

1. **`FunctionHistoryRecorder` 消费点**：历史记录上下键读取点未在静态代码中找到（已实测为有效写表）〔未知〕。
2. **`GraphwarComputerPlayerManager` 细节**：`handle_tick` 线程收尾段的逐句指令语义，以及 `computer_function_thread` 的 x86 精确地址（当前按区间夹逼推断为 `0x47a300`）〔推断 / 未知〕。
3. **`GraphwarGameStateManager` 4 个未实现处理器体内的 6 处 `add_event` 载荷形状**：需逐字节解码后再补行为并升档 `wired`〔未知〕。
4. **`fixtures/name_to_addr.tsv` 两处旧条目待更新**：`graphwar_name_manager::new`（真值 `0x519100`）与 `function_history_recorder::new`（真值 `0x3f10a0`）在旧表中仍标歧义/未知。

验证命令：

```bash
CARGO_HOME=$PWD/.reference/cargo-home CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target \
  cargo test --offline --features gdext-bindings slot_tiers_are_the_four_word_vocabulary
.reference/godot/Godot_v4.7.2-stable_linux.x86_64 --headless --path client --script res://tools/assemble_check.gd
```
