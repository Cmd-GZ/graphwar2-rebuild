# [graphwar_play_screen_control](graphwar_play_screen_control.md) · Part 2

### `L2704–L2706`

```rust
// ---------------------------------------------------------------------------
// 14. `add_tie_icon` + `update_end_game_pop_up`（Wave 2A 完整还原）
// ---------------------------------------------------------------------------
```

### `L2708` — trait TieIconSink

```rust
/// `GraphwarPlayScreenControl::add_tie_icon` 所需的宿主接缝（纯逻辑可测 + Godot 宿主复用）。
```

### `L2710` — type Node: Copy
- Scope: `trait TieIconSink`

```rust
/// 节点句柄。
```

### `L2712` — type Texture: Copy
- Scope: `trait TieIconSink`

```rust
/// 贴图句柄。
```

### `L2715` — fn get_node_by_name_rec(&mut self, name: &str) -> Option<Self::Node>
- Scope: `trait TieIconSink`

```rust
/// 按节点名递归查找（`VictoryPlayerContainer1` / `SkinIcon`）。
```

### `L2717` — fn set_visible(&mut self, node: Self::Node, visible: bool)
- Scope: `trait TieIconSink`

```rust
/// `CanvasItem::set_visible(node, visible)`。
```

### `L2719` — fn empty_set_texture(&mut self) -> Option<Self::Texture>
- Scope: `trait TieIconSink`

```rust
/// 取 `TextureLoader` 中的 `empty_set.svg` 贴图（`TextureLoader+0x290`）。
```

### `L2721` — fn call_set_texture(&mut self, node: Self::Node, texture: Self::Texture)
- Scope: `trait TieIconSink`

```rust
/// `Object::call(node, "set_texture", [texture.to_variant()])`。
```

### `L2727` — struct EndGamePlayer

```rust
/// 结算弹窗读取的玩家摘要行（供 [`compute_team_overview`] 与 [`EndGamePopUpHost`] 共用）。
```

### `L2730` — `struct EndGamePlayer`

```rust
/// 玩家实体 id（`GraphwarPlayerManager` 键）。
```

### `L2732` — `struct EndGamePlayer`

```rust
/// 玩家所属连接 id（与 `GraphwarLocalPlayerManager` 比对）。
```

### `L2734` — `struct EndGamePlayer`

```rust
/// 队伍判别值（`Some(0)` = Team1，`Some(1)` = Team2，`None` = 无队/哨兵 2）。
```

### `L2736` — `struct EndGamePlayer`

```rust
/// 是否由 `GraphwarComputerPlayerManager` 接管（机器人不计入本地人类阵营）。
```

### `L2740` — fn compute_team_overview(

```rust
/// 离线摘要的适配。运行时从模块容器取本地 ID，见 `GraphwarDrawUtil`。
```

### `L2758–L2766` — fn end_game_banner_texts(

```rust
/// 按原版 `update_end_game_pop_up` 的精确分支计算 `(TeamVictoryLabel, SelfVictoryLabel)`。
///
/// 档位：**观测**（三平台指令逐分支闭合）：
/// * `GraphwarGameResult::Team1`（Team1 胜）：
///   - `has_local_team1 && !has_local_team2` ⇒ `("Team 1 Victory!", "YOU WON")`
///   - `!has_local_team1 && has_local_team2` ⇒ `("Team 1 Victory!", "YOU lOST")`（小写 `l`）
///   - `has_local_team1 == has_local_team2`（旁观 / 回放 / 本机双人热座）⇒ `("Team 1 Victory!", "")`
/// * `GraphwarGameResult::Team2`（Team2 胜）：对称；
/// * `GraphwarGameResult::Draw`（平局）⇒ `("Tie!", "YOU DID NOT WIN")`。
```

### `L2774` — inline: `VICTORY_TEXTS[2]`

```rust
// "YOU WON"
```

### `L2776` — inline: `VICTORY_TEXTS[4]`

```rust
// "YOU lOST"
```

### `L2780` — inline: `(VICTORY_TEXTS[0], self_text)`

```rust
// "Team 1 Victory!"
```

### `L2784` — inline: `VICTORY_TEXTS[2]`

```rust
// "YOU WON"
```

### `L2786` — inline: `VICTORY_TEXTS[4]`

```rust
// "YOU lOST"
```

### `L2790` — inline: `(VICTORY_TEXTS[1], self_text)`

```rust
// "Team 2 Victory!"
```

### `L2792` — inline: `GraphwarGameResult::Draw => (VICTORY_TEXTS[5], VICTORY_TEXTS[3]),`

```rust
// ("Tie!", "YOU DID NOT WIN")
```

### `L2796–L2799` — trait EndGamePopUpHost

```rust
/// `GraphwarPlayScreenControl::update_end_game_pop_up` 所需的完整宿主能力。
///
/// 设计原则：本 trait 只提供节点查找、文案/可见性/贴图写入与 manager 只读查询，
/// 不重复任何胜负分支或槽位循环逻辑，Wave 2B 可直接为真实 Godot 场景树实现本 trait。
```

### `L2801` — type Node: Copy
- Scope: `trait EndGamePopUpHost`

```rust
/// 节点句柄。
```

### `L2803` — type Texture: Copy
- Scope: `trait EndGamePopUpHost`

```rust
/// 贴图句柄。
```

### `L2806` — fn get_node_by_name_rec(&mut self, name: &str) -> Option<Self::Node>
- Scope: `trait EndGamePopUpHost`

```rust
/// `GraphwarNodes::get_node_by_name_rec`。
```

### `L2808` — fn get_child_icon(&mut self, container: Self::Node, name: &str) -> Option<Self::Node>
- Scope: `trait EndGamePopUpHost`

```rust
/// 在指定容器子树内按名查找图标子节点（`SkinIcon` / `FaceIcon` / `HatIcon`）。
```

### `L2813` — fn set_label_text(&mut self, label: Self::Node, text: &str)
- Scope: `trait EndGamePopUpHost`

```rust
/// `Label::set_text`。
```

### `L2815` — fn set_visible(&mut self, node: Self::Node, visible: bool)
- Scope: `trait EndGamePopUpHost`

```rust
/// `CanvasItem::set_visible`。
```

### `L2817` — fn clear_texture(&mut self, node: Self::Node)
- Scope: `trait EndGamePopUpHost`

```rust
/// `Object::call(node, "set_texture", [Variant::nil()])`（清空 1..=10 槽旧贴图）。
```

### `L2819` — fn call_set_texture(&mut self, node: Self::Node, texture: Self::Texture)
- Scope: `trait EndGamePopUpHost`

```rust
/// `Object::call(node, "set_texture", [texture.to_variant()])`。
```

### `L2821` — fn has_cached_texture(&self, kind: VictoryTextureKind, entity_id: u32) -> bool
- Scope: `trait EndGamePopUpHost`

```rust
/// 皮肤/脸/帽贴图缓存是否有该实体记录。
```

### `L2823` — fn get_texture(&mut self, kind: VictoryTextureKind, entity_id: u32) -> Option<Self::Textur...
- Scope: `trait EndGamePopUpHost`

```rust
/// `GraphwarTextureLoader::get_*_texture`。
```

### `L2825` — fn empty_set_texture(&mut self) -> Option<Self::Texture>
- Scope: `trait EndGamePopUpHost`

```rust
/// `TextureLoader` 中的 `empty_set.svg` 贴图（平局图标）。
```

### `L2828` — fn team_overview(&self) -> TeamOverview
- Scope: `trait EndGamePopUpHost`

```rust
/// `GraphwarDrawUtil::get_team_overview`。
```

### `L2830` — fn game_result(&self) -> Option<GraphwarGameResult>
- Scope: `trait EndGamePopUpHost`

```rust
/// `GraphwarGameStateManager` 的胜负结果，未定时为 `None`。
```

### `L2832` — fn player_ids(&self) -> Vec<u32>
- Scope: `trait EndGamePopUpHost`

```rust
/// `GraphwarPlayerManager` 玩家 id 列表。
```

### `L2834` — fn all_position_entity_ids(&self) -> Vec<u32>
- Scope: `trait EndGamePopUpHost`

```rust
/// `GraphwarPlanePosManager::get_all_positions()` 实体 id 列表（用于无玩家匹配时的靶子兜底）。
```

### `L2836` — fn team_of(&self, entity_id: u32) -> Option<u8>
- Scope: `trait EndGamePopUpHost`

```rust
/// `GraphwarTeamManager::get_team(entity_id)`（`Some(0)`=Team1，`Some(1)`=Team2，`None`=2）。
```

### `L2840` — struct EndGamePopUpResult

```rust
/// `update_end_game_pop_up` 执行结果摘要（供调用方与外部真值测试校验）。
```

### `L2843` — `struct EndGamePopUpResult`

```rust
/// 写入 `TeamVictoryLabel` 的文本。
```

### `L2845` — `struct EndGamePopUpResult`

```rust
/// 写入 `SelfVictoryLabel` 的文本（旁观/回放/双人热座为 `""`）。
```

### `L2847` — `struct EndGamePopUpResult`

```rust
/// 复位清理的 `VictoryPlayerContainer1..=10` 槽位数（恒为 10）。
```

### `L2849` — `struct EndGamePopUpResult`

```rust
/// 已填充的 `(entity_id, slot_index)` 列表（1 基槽位序号）。
```

### `L2851` — `struct EndGamePopUpResult`

```rust
/// 是否触发了 `PlanePosManager::get_all_positions()` 兜底循环（例如纯靶子关 Team2 获胜）。
```

### `L2853` — `struct EndGamePopUpResult`

```rust
/// 是否调用了 `add_tie_icon`。
```

### `L2930–L2936` — fn add_tie_icon<S>(&self, sink: &mut S) -> bool
- Scope: `impl GraphwarPlayScreenControl`

```rust
/// `GraphwarPlayScreenControl::add_tie_icon`（Linux `0x3d9000` / arm64 + Win COFF 实证）。
///
/// 1. 查找 `VictoryPlayerContainer1` 及其子节点 `SkinIcon`；
/// 2. 将 `VictoryPlayerContainer1` 设为可见（`set_visible(true)`）；
/// 3. 对 `SkinIcon` 调用 `set_texture(empty_set.svg)`。
///
/// 档位：**观测**。
```

### `L2956–L2967` — fn update_end_game_pop_up<H>(&self, host: &mut H) -> Option<EndGamePopUpResult>
- Scope: `impl GraphwarPlayScreenControl`

```rust
/// `GraphwarPlayScreenControl::update_end_game_pop_up`（Linux `0x3da130` / arm64 + Win COFF 实证）。
///
/// 逐段与原版二进制等价（**观测**）：
/// 1. 取 `TeamVictoryLabel` 与 `SelfVictoryLabel`；
/// 2. 读取 `team_overview` 和胜负结果，未定时返回，已定时写入两条文案。
/// 3. 复位槽位 `1..=10`：`set_visible(false)` 并清空 `SkinIcon`/`FaceIcon`/`HatIcon` 贴图
///    （原版**不**修改 `custom_minimum_size`，不存在仿制品的 `SLOT_ROW_FRACTION`）；
/// 4. 遍历 `PlayerManager`：将属于胜方的玩家按 `1, 2, ...` 顺序写入 `add_player_victory_icon`；
///    若为平局（`Draw`）则立即调 `add_tie_icon` 并返回；
/// 5. 若第 4 步未写入任何玩家（例如纯打靶关 Team2 获胜或空玩家表回放），回退遍历
///    `PlanePosManager::get_all_positions()`，找到首个匹配实体写入 `add_player_victory_icon`
///    （或平局时 `add_tie_icon`）后立即结束。
```

### `L2980` — `impl GraphwarPlayScreenControl > fn update_end_game_pop_up<H>(&self, host: &mut H) -> Option<EndGamePopUpResult>`

```rust
// Linux 0x3da2e9 → 0x1bea50[3] → 0x3daea6 直接归还借用并返回。
```

### `L2986` — `impl GraphwarPlayScreenControl > fn update_end_game_pop_up<H>(&self, host: &mut H) -> Option<EndGamePopUpResult>`

```rust
// 复位槽位 1..=10：隐藏容器并将三层图标贴图置 nil（不改 custom_minimum_size）。
```

### `L3009` — `impl GraphwarPlayScreenControl > fn update_end_game_pop_up<H>(&self, host: &mut H) -> Option<EndGamePopUpResult>`

```rust
// 循环 1：遍历 PlayerManager。
```

### `L3049` — `impl GraphwarPlayScreenControl > fn update_end_game_pop_up<H>(&self, host: &mut H) -> Option<EndGamePopUpResult>`

```rust
// 循环 2：PlayerManager 中未命中任何胜方玩家时，回退至 PlanePosManager（例如打靶关 Team2 胜）。
```

### `L3094–L3096`

```rust
// ---------------------------------------------------------------------------
// 15. `process`（Linux `0x3dcbb0` / arm64 + Win COFF 完整 4 段还原）
// ---------------------------------------------------------------------------
```

### `L3098` — enum PlayPauseIcon

```rust
/// `PlayPauseButton` 的目标图标状态（`process` C 段）。档位：**观测**。
```

### `L3101` — `enum PlayPauseIcon`

```rust
/// 暂停态（`tick_override_nanos == 1_000_000_000`）⇒ 显示 `play_option.svg`（`TextureLoader+0x250`）。
```

### `L3103` — `enum PlayPauseIcon`

```rust
/// 播放态 ⇒ 显示 `pause_option.svg`（`TextureLoader+0x240`）。
```

### `L3107–L3113` — fn format_timer_label(

```rust
/// `process` A 段：`TimerLabel` 格式化（**逐位**验证 `core::fmt` 模板）。
///
/// * `end_of_turn_tick == Some(end)` ⇒ `rem = end.saturating_sub(now_tick)`，
///   `format!("{:02}:{:02}", rem / 3600, (rem / 60) % 60)`（向下取整，解释了 3m 首刻即显示 `02:59`）；
/// * `end_of_turn_tick == None` 且 `turn_limit == Some(limit)` ⇒
///   `format!("{:^5}", limit.saturating_sub(turn_count))`（居中宽 5，空格填充）；
/// * 两者皆 `None`（无限时且无回合上限）⇒ `"     "`（**5 个 ASCII 空格**，非空串）。
```

### `L3133` — fn play_pause_is_paused(tick_override_nanos: u32) -> bool

```rust
/// `process` C 段：由 `GraphwarTickHandler+0x28` 的纳秒覆盖哨兵判断是否处于暂停态。档位：**观测**。
```

### `L3138–L3143` — fn y_button_disabled_for_function_mode(function_mode: u8) -> bool

```rust
/// `process` D 段：`YButton` 的禁用判据（`function_mode ^ 1`）。
///
/// * `function_mode == 0`（`NormalFunction`）⇒ `disabled = true`；
/// * `function_mode == 1`（`DiffEqFunction`）⇒ `disabled = false`（允许输入 `y`）。
///
/// 档位：**观测**（驳斥仿制客户端恒定禁用的旧实现）。
```

### `L3148–L3149` — fn rgb_to_entry_color(rgb: Option<[u8; 3]>) -> [f32; 4]

```rust
/// `process` B 段：将 `ColorManager` 的 RGB 三字节转为 Godot `Color` 浮点四元组；
/// 缺省色为 `(50/255, 50/255, 50/255, 1.0)`。档位：**观测**。
```

### `L3162` — trait PlayScreenProcessHost

```rust
/// `GraphwarPlayScreenControl::process` 所需的完整宿主能力（涵盖 A/B/C/D 四段）。
```

### `L3164` — type Label: Copy
- Scope: `trait PlayScreenProcessHost`

```rust
/// `ViewFunctionsLabel` 句柄。
```

### `L3167` — fn has_game_client(&self) -> bool
- Scope: `trait PlayScreenProcessHost`

```rust
/// `[backend+0x1e0] != 0`：当前是否存在活跃的 `GraphwarGameClient`。
```

### `L3170–L3171` — fn now_tick(&self) -> u32
- Scope: `trait PlayScreenProcessHost`

```rust
// --- Section A: TimerLabel ---
/// `GraphwarTickHandler` 当前整数 tick（`+0x40`）。
```

### `L3173` — fn end_of_turn_tick(&self) -> Option<u32>
- Scope: `trait PlayScreenProcessHost`

```rust
/// `GraphwarTurnManager::get_end_of_turn_tick()`。
```

### `L3175` — fn turn_limit(&self) -> Option<u32>
- Scope: `trait PlayScreenProcessHost`

```rust
/// `GraphwarGameStateManager` 回合上限（`+0xc8` 标志 + 数值）。
```

### `L3177` — fn turn_count(&self) -> u32
- Scope: `trait PlayScreenProcessHost`

```rust
/// `GraphwarGameStateManager` 已进行回合数。
```

### `L3179` — fn set_timer_text(&mut self, text: &str)
- Scope: `trait PlayScreenProcessHost`

```rust
/// `TimerLabel::set_text`。
```

### `L3182–L3183` — fn game_state(&self) -> u8
- Scope: `trait PlayScreenProcessHost`

```rust
// --- Section B: ViewFunctionsLabel ---
/// `GraphwarGameStateManager` 当前状态字节（`2` = `WaitingForFunctions`）。
```

### `L3185` — fn function_mode(&self) -> u8
- Scope: `trait PlayScreenProcessHost`

```rust
/// `GraphwarModeManager+0x1a`（`0` = `NormalFunction`，`1` = `DiffEqFunction`）。
```

### `L3187` — fn current_turn_soldiers(&self) -> Vec<u32>
- Scope: `trait PlayScreenProcessHost`

```rust
/// `GraphwarTurnManager::get_current_turn_soldiers()`。
```

### `L3189` — fn soldier_owner(&self, soldier_id: u32) -> Option<u32>
- Scope: `trait PlayScreenProcessHost`

```rust
/// `GraphwarSoldierManager` 士兵所属玩家 id。
```

### `L3191` — fn function_text(&self, soldier_id: u32) -> Option<String>
- Scope: `trait PlayScreenProcessHost`

```rust
/// `GraphwarFunctionManager::get_function_text(soldier_id)`。
```

### `L3193` — fn player_name(&self, player_id: u32) -> Option<String>
- Scope: `trait PlayScreenProcessHost`

```rust
/// `GraphwarNameManager` 玩家名字。
```

### `L3195` — fn player_color(&self, player_id: u32) -> Option<[u8; 3]>
- Scope: `trait PlayScreenProcessHost`

```rust
/// `GraphwarColorManager` 玩家颜色（RGB 三字节）。
```

### `L3197` — fn function_history(&self) -> &[crate::function_history_recorder::FunctionData]
- Scope: `trait PlayScreenProcessHost`

```rust
/// `FunctionHistoryRecorder` 历史列表（`process` 以**逆序**遍历）。
```

### `L3200` — fn view_functions_label(&mut self) -> Self::Label
- Scope: `trait PlayScreenProcessHost`

```rust
/// `ViewFunctionsLabel` 节点句柄。
```

### `L3202` — fn rich_text_clear(&mut self, label: Self::Label)
- Scope: `trait PlayScreenProcessHost`

```rust
/// `RichTextLabel::clear`。
```

### `L3204` — fn rich_text_push_color(&mut self, label: Self::Label, color: [f32; 4])
- Scope: `trait PlayScreenProcessHost`

```rust
/// `RichTextLabel::push_color`。
```

### `L3206` — fn rich_text_get_size(&mut self, label: Self::Label) -> (f32, f32)
- Scope: `trait PlayScreenProcessHost`

```rust
/// `Control::get_size`。
```

### `L3208` — fn rich_text_push_font_size(&mut self, label: Self::Label, size: i32)
- Scope: `trait PlayScreenProcessHost`

```rust
/// `RichTextLabel::push_font_size`。
```

### `L3210` — fn rich_text_push_outline_size(&mut self, label: Self::Label, size: i32)
- Scope: `trait PlayScreenProcessHost`

```rust
/// `RichTextLabel::push_outline_size`。
```

### `L3212` — fn rich_text_push_outline_color(&mut self, label: Self::Label, color: [f32; 4])
- Scope: `trait PlayScreenProcessHost`

```rust
/// `RichTextLabel::push_outline_color`。
```

### `L3214` — fn rich_text_append_text(&mut self, label: Self::Label, text: &str)
- Scope: `trait PlayScreenProcessHost`

```rust
/// `RichTextLabel::append_text`。
```

### `L3216` — fn rich_text_pop(&mut self, label: Self::Label)
- Scope: `trait PlayScreenProcessHost`

```rust
/// `RichTextLabel::pop`。
```

### `L3219–L3220` — fn tick_override_nanos(&self) -> u32
- Scope: `trait PlayScreenProcessHost`

```rust
// --- Section C: PlayPauseButton ---
/// `GraphwarTickHandler+0x28` 覆盖纳秒值（`1_000_000_000` 表示暂停）。
```

### `L3222` — fn current_play_pause_icon(&self) -> Option<PlayPauseIcon>
- Scope: `trait PlayScreenProcessHost`

```rust
/// 当前 `PlayPauseButton` 上显示的图标态（若相同则不重复调用 `set_button_icon`）。
```

### `L3224` — fn set_play_pause_icon(&mut self, icon: PlayPauseIcon)
- Scope: `trait PlayScreenProcessHost`

```rust
/// `PlayPauseButton::set_button_icon`。
```

### `L3227–L3228` — fn y_button_is_disabled(&self) -> bool
- Scope: `trait PlayScreenProcessHost`

```rust
// --- Section D: YButton ---
/// `YButton::is_disabled()`。
```

### `L3230` — fn set_y_button_disabled(&mut self, disabled: bool)
- Scope: `trait PlayScreenProcessHost`

```rust
/// `YButton::set_disabled(disabled)`。
```

### `L3234` — struct ProcessReport

```rust
/// 单帧 `GraphwarPlayScreenControl::process` 的执行摘要（诊断/测试观测用）。
```

### `L3237` — `struct ProcessReport`

```rust
/// 是否越过了 `[backend+0x1e0] != 0` 闸门。
```

### `L3239` — `struct ProcessReport`

```rust
/// A 段写入 `TimerLabel` 的文本。
```

### `L3241` — `struct ProcessReport`

```rust
/// B 段是否因脏闸门触发了 `ViewFunctionsLabel` 刷新。
```

### `L3243` — `struct ProcessReport`

```rust
/// B 段追加的待开火条目数（`WaitingForFunctions`）。
```

### `L3245` — `struct ProcessReport`

```rust
/// B 段逆序追加的历史条目数（`FunctionHistoryRecorder`）。
```

### `L3247` — `struct ProcessReport`

```rust
/// C 段是否更新了 `PlayPauseButton` 图标。
```

### `L3249` — `struct ProcessReport`

```rust
/// D 段是否更新了 `YButton.disabled`。
```

### `L3304–L3314` — fn process<H>(&mut self, host: &mut H) -> ProcessReport
- Scope: `impl GraphwarPlayScreenControl`

```rust
/// `GraphwarPlayScreenControl::process`（Linux `0x3dcbb0` / arm64 + Win COFF 实证）。
///
/// 以 `[backend+0x1e0] != 0` 为总闸门，顺序执行四段同步：
/// * **A 段 `TimerLabel`**：`{:02}:{:02}` / `{:^5}` / `"     "`（5 空格）；
/// * **B 段 `ViewFunctionsLabel`**：脏闸门（事件脏 / 状态变更 / 开关脏 / `refresh_tick` 到点）→
///   清空标签 → 若 `view_functions == true`，先在 `WaitingForFunctions(2)` 下追加当前回合士兵函数，
///   再在**所有状态**下逆序遍历 `FunctionHistoryRecorder` 追加历史函数；
/// * **C 段 `PlayPauseButton`**：依据 `tick_override_nanos == 1_000_000_000` 切换播放/暂停图标；
/// * **D 段 `YButton`**：依据 `ModeManager+0x1a` 同步 `set_disabled(function_mode ^ 1)`。
///
/// 档位：**观测**（A 段格式串为**逐位**；`refresh_tick` 写点为**未知**）。
```

### `L3325` — `impl GraphwarPlayScreenControl > fn process<H>(&mut self, host: &mut H) -> ProcessReport`

```rust
// --- Section A: TimerLabel ---
```

### `L3336` — `impl GraphwarPlayScreenControl > fn process<H>(&mut self, host: &mut H) -> ProcessReport`

```rust
// --- Section B: ViewFunctionsLabel ---
```

### `L3375` — `impl GraphwarPlayScreenControl > fn process<H>(&mut self, host: &mut H) -> ProcessReport`

```rust
// 在所有状态下逆序遍历 FunctionHistoryRecorder。
```

### `L3390` — `impl GraphwarPlayScreenControl > fn process<H>(&mut self, host: &mut H) -> ProcessReport`

```rust
// --- Section C: PlayPauseButton ---
```

### `L3401` — `impl GraphwarPlayScreenControl > fn process<H>(&mut self, host: &mut H) -> ProcessReport`

```rust
// --- Section D: YButton ---
```

### `L3412–L3414`

```rust
// ---------------------------------------------------------------------------
// 16. 实时 Godot 宿主接缝（Wave 2B 挂载用，仅 `gdext-bindings` 启用）
// ---------------------------------------------------------------------------
```

### `L3416–L3417` — mod godot_host

```rust
/// `GraphwarPlayScreenControl` 的实时 Godot 宿主实现（非 `GodotClass`；原版由
/// `GraphwarRootNode` 以 `Rc<RefCell<GraphwarPlayScreenControl>>` 持有）。
```

### `L3435` — fn find_node_rec(root: &Gd<Node>, name: &str) -> Option<Gd<Node>>
- Scope: `mod godot_host`

```rust
/// 在子树内按节点名深度优先查找（与原版 `GraphwarNodes::get_node_by_name_rec` 同语义）。
```

### `L3451` — struct PlayScreenButtonTextures
- Scope: `mod godot_host`

```rust
/// 供按钮图标刷新使用的贴图组（由 `GraphwarTextureLoader` 提供）。
```

### `L3454` — `mod godot_host > struct PlayScreenButtonTextures`

```rust
/// `(hide_names, view_names)` 对应 `show_names = false / true`。
```

### `L3456` — `mod godot_host > struct PlayScreenButtonTextures`

```rust
/// `(view_recent_functions, view_all_functions)` 对应 `view_functions = false / true`。
```

### `L3458` — `mod godot_host > struct PlayScreenButtonTextures`

```rust
/// `(pause_option, play_option)` 对应 `paused = false / true`。
```

### `L3460` — `mod godot_host > struct PlayScreenButtonTextures`

```rust
/// 平局图标 `res://empty_set.svg`。
```

### `L3465` — fn from_texture_loader(
- Scope: `mod godot_host > impl PlayScreenButtonTextures`

```rust
/// 从已初始化的 `GodotTextureLoader` 填充全部对局控件贴图句柄。
```

### `L3487` — struct PendingFunctionEntry
- Scope: `mod godot_host`

```rust
/// `WaitingForFunctions` 阶段单条待开火士兵函数快照（供 `process_snapshot` B 段使用）。
```

### `L3495` — struct PlayScreenFrameSnapshot
- Scope: `mod godot_host`

```rust
/// 供 `GodotPlayScreenHost::process_snapshot` 驱动核心 4 段 `process` 的帧快照。
```

### `L3512` — struct GodotPlayScreenHost
- Scope: `mod godot_host`

```rust
/// 绑定到 `play_screen.tscn`（及可选 `endgame_pop_up.tscn`）真实节点的宿主。
```

### `L3514` — `mod godot_host > struct GodotPlayScreenHost`

```rust
/// 核心状态机（144 B 控制器语义）。
```

### `L3516` — `mod godot_host > struct GodotPlayScreenHost`

```rust
/// `PlayScreen` 根节点。
```

### `L3518` — `mod godot_host > struct GodotPlayScreenHost`

```rust
/// 可选 `EndGamePopUp` 根节点（平局/胜负弹窗节点查找起点）。
```

### `L3520` — `mod godot_host > struct GodotPlayScreenHost`

```rust
/// `TimerLabel`。
```

### `L3522` — `mod godot_host > struct GodotPlayScreenHost`

```rust
/// `ViewFunctionsLabel`（`z_index = 10`）。
```

### `L3524` — `mod godot_host > struct GodotPlayScreenHost`

```rust
/// `ViewFunctionButton`。
```

### `L3526` — `mod godot_host > struct GodotPlayScreenHost`

```rust
/// `ShowNames`。
```

### `L3528` — `mod godot_host > struct GodotPlayScreenHost`

```rust
/// `PlayPauseButton`。
```

### `L3530` — `mod godot_host > struct GodotPlayScreenHost`

```rust
/// `YButton`。
```

### `L3532` — `mod godot_host > struct GodotPlayScreenHost`

```rust
/// 按钮与平局贴图句柄。
```

### `L3537–L3538` — fn bind_from_play_screen(
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 从已挂载的 `PlayScreen` 节点树构造宿主，设置 `ViewFunctionsLabel.z_index = 10`，
/// 清空场景占位文本并按初始状态同步 `ShowNames` / `ViewFunctionButton` 图标。
```

### `L3583` — fn set_end_game_pop_up(&mut self, popup: Gd<Control>)
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 更新 `EndGamePopUp` 节点引用（若挂接时弹窗后创建）。
```

### `L3588` — fn show_names(&self) -> bool
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 当前名字显示开关状态。
```

### `L3593` — fn view_functions(&self) -> bool
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 当前二态函数历史开关状态。
```

### `L3598` — fn on_function_event(&mut self)
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 标记函数信息/开火事件脏位，触发下一帧 `ViewFunctionsLabel` 刷新。
```

### `L3603` — fn reset_for_match(&mut self)
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 新开局/退局时复位 `ViewFunctionsLabel` 与状态脏位。
```

### `L3613` — fn set_replay_buttons(&mut self, replay: bool) -> usize
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 切换 5 个回放/对局布局节点可见性（直接调用 `CanvasItem::set_visible`）。
```

### `L3626` — fn clear_view_functions_label(&mut self)
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 清空 `ViewFunctionsLabel`。
```

### `L3634` — fn append_debug_text(&mut self, text: String)
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 根节点输出保存结果时，与函数记录共用同一个 RichTextLabel。
```

### `L3642` — fn toggle_names(&mut self) -> bool
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 切换名字显示并同步 `ShowNames` 图标。
```

### `L3653` — fn toggle_view_functions(&mut self) -> bool
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 切换函数历史面板（二态 `bool`）并同步 `ViewFunctionButton` 图标与脏标记。
```

### `L3664` — fn add_tie_icon(&mut self) -> bool
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 在 `EndGamePopUp` 上执行 `add_tie_icon`。
```

### `L3678–L3679` — fn update_end_game_pop_up<F>(
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 在真实的 `EndGamePopUp` 节点树上执行完整 `update_end_game_pop_up`（重置 1..=10 槽、
/// 写入胜负横幅与胜利者/靶子/平局图标，零逻辑重复）。
```

### `L3707–L3708` — fn process_snapshot(&mut self, snapshot: &PlayScreenFrameSnapshot) -> ProcessReport
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 驱动核心 4 段 `GraphwarPlayScreenControl::process`（A `TimerLabel` /
/// B `ViewFunctionsLabel` / C `PlayPauseButton` / D `YButton`）落地至真实 Godot 节点。
```

### `L3719` — fn set_timer_text(&mut self, text: &str)
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 写入 `TimerLabel`。
```

### `L3724` — fn sync_play_pause_icon(&mut self, icon: PlayPauseIcon)
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 同步 `PlayPauseButton` 图标（与当前图标一致时跳过）。
```

### `L3741` — fn sync_y_button_disabled(&mut self, disabled: bool)
- Scope: `mod godot_host > impl GodotPlayScreenHost`

```rust
/// 同步 `YButton.disabled`。
```

### `L4066–L4067` — struct GodotEndGamePopUpHost<F>
- Scope: `mod godot_host`

```rust
/// 将真实 `EndGamePopUp` 节点树适配为 [`super::EndGamePopUpHost`]，供 Wave 2B 直接调用
/// `core.update_end_game_pop_up(&mut host)`，零逻辑重复。
```
