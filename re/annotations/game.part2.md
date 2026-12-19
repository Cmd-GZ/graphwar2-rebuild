# [game](game.md) · Part 2

### `L2664–L2666` — `mod tests > fn timeout_skips_the_player_without_moving_the_cursor()`

```rust
// ⚠️ "回合超时 = 跳过该玩家"是**用户口述、未独立验证**的规则
// （`docs/HANDOVER` §7.10 第 2 条）。本测试只钉住"这个分支做了什么"，
// 不是"真游戏就是这么做的"。
```

### `L2677` — `mod tests > fn timeout_skips_the_player_without_moving_the_cursor()`

```rust
// 游标**不推进**（本实现的取法；真行为未定，见 `docs/109` §2.7 第 1 条）。
```

### `L2692` — `mod tests > fn ai_evolves_only_for_computer_players_and_only_its_own_soldier()`

```rust
// 没有电脑玩家 ⇒ 一次都不跑（`computer_player_manager` 只服务电脑玩家）。
```

### `L2697` — `mod tests > fn ai_evolves_only_for_computer_players_and_only_its_own_soldier()`

```rust
// 标成电脑玩家 ⇒ 只为**轮转判出来的那个**士兵进化一次。
```

### `L2704` — `mod tests > fn ai_evolves_only_for_computer_players_and_only_its_own_soldier()`

```rust
// 同一玩家的另一个士兵、另一个玩家的士兵都不该被动过（`docs/98` §3.3）。
```

### `L2732–L2733` — fn wiring_is_deterministic_for_the_same_seed()
- Scope: `mod tests`

```rust
/// 同一 seed + 同一串回合 + 不限时 ⇒ 函数槽**逐位相同**
/// （`docs/06-verification.md` (6-17.1) 的"给定同一串消息，状态转移函数逐位"）。
```

### `L2760–L2761` — `mod tests > fn ai_budget_defaults_to_the_game_value()`

```rust
// 真游戏 25 s（`0x51b7cf cmp $0x19`，`docs/93`）。此前 `evolve()` 传的是 `None`，
// 上限**实际没生效**；接线后默认必须接上。
```

### `L2769–L2771` — `mod tests`

```rust
// -----------------------------------------------------------------
// AI 说话：token → 文本 → `FunctionInfo`（`docs/127-ai-speaks.md`）
// -----------------------------------------------------------------
```

### `L2773` — fn ai_info(st: &TurnStart) -> Option<crate::_scaffold::protocol::RawMessage>
- Scope: `mod tests`

```rust
/// 本回合 AI 报的那条 `FunctionInfo`（键盘名 + 字段都过一遍协议解析器）。
```

### `L2782–L2783` — fn ai_turn_broadcasts_its_function_as_text()
- Scope: `mod tests`

```rust
/// **接线验收（内核层）**：电脑玩家的回合里必须有一条 `FunctionInfo`，
/// `owner_id` 是 **soldier_id**、文本是槽里 token 的 `to_text`、修正字段是 `null`。
```

### `L2789` — `mod tests > fn ai_turn_broadcasts_its_function_as_text()`

```rust
// 回合头三条 + AI 的一条，顺序照真实抓包（`FunctionInfo` 在 `WaitingForFunctions` 之后）。
```

### `L2800` — `mod tests > fn ai_turn_broadcasts_its_function_as_text()`

```rust
// 文本**只**来自槽里的 token（不是常量、不是客户端给的那条 "0.00"）。
```

### `L2804` — `mod tests > fn ai_turn_broadcasts_its_function_as_text()`

```rust
// 提交时没有修正文本（抓包帧 135/158/200）。
```

### `L2807` — `mod tests > fn ai_turn_broadcasts_its_function_as_text()`

```rust
// 与 `TurnStart.evolution`（同一份 token）同源。
```

### `L2812` — fn human_turns_do_not_speak()
- Scope: `mod tests`

```rust
/// 人类玩家的回合**一条都不多**（不替人类编函数）。
```

### `L2821` — fn each_ai_speaks_for_its_own_soldier()
- Scope: `mod tests`

```rust
/// 多个 AI：各说各的，`owner_id` 各自是自己的 `soldier_id`，文本各自对应自己的槽。
```

### `L2835` — `mod tests > fn each_ai_speaks_for_its_own_soldier()`

```rust
// 互换就说明写串了：各自的文本必须等于各自槽里的 token 转出来那份。
```

### `L2841` — fn ai_function_info_owner_is_the_soldier_not_the_player()
- Scope: `mod tests`

```rust
/// `owner_id` 不是 `player_id`：玩家 229 的射手是 231，报文里必须是 231。
```

### `L2849` — `mod tests > fn ai_function_info_owner_is_the_soldier_not_the_player()`

```rust
// `Match::fire` 那条（修正版）也是同一个 owner_id。
```

### `L2859–L2860` — fn empty_slot_speaks_the_captured_empty_form()
- Scope: `mod tests`

```rust
/// 空槽（还没进化过）也得能发：与抓包里那条空 `FunctionInfo` 同形；
/// 修正版就是抓样的 `" + 10.990"`（`docs/24` §6.2）。
```

### `L2875–L2876` — fn ai_text_round_trips_through_the_parser()
- Scope: `mod tests`

```rust
/// AI 的文本**能被 `parse` 吃回去**（`docs/119` §5：`to_text` 不是单射，
/// 但"文本 → token → 文本"对本局这批 token 是恒等 —— 不动点）。
```

### `L2902` — fn population_scope_is_explicit()
- Scope: `mod tests`

```rust
/// 独立对局工具的显式缓存选项。原版按玩家下的士兵区分。
```

### `L2918–L2921` — fn player_info_message_matches_the_captured_bytes()
- Scope: `mod tests`

```rust
/// `PlayerInfo` 的报文文本必须与抓包**逐字节**相同（`docs/139` §4）。
///
/// 夹具里那两行是原版客户端的入向报文（`fixtures/protocol_match.jsonl:36–37`），
/// 所以这条测试同时钉住"字段名 / 顺序 / 没有空白"三件事。
```

### `L2929` — `mod tests > fn player_info_message_matches_the_captured_bytes()`

```rust
// 第二个样本（同一个 connection_id 上的第二名玩家）也走同一个函数。
```

### `L2934` — `mod tests > fn player_info_message_matches_the_captured_bytes()`

```rust
// 解析回来仍然是一条单键消息，键名 = `PlayerInfo`（客户端按它分派）。
```
