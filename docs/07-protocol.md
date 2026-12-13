# 07 · 事件协议与线格式

联机通信（客户端 ↔ 服务端、客户端/房主 ↔ broker、局域网发现）与游戏内部事件总线共用同一套事件体系：`enum GraphwarEvent`（共 **74** 个变体，判别值 `0..=73`）。本篇记录线格式规则、全部 74 个事件的字段与判别值、7 个字符串枚举的完整值域、实机抓包验证结果，以及单回合典型报文序列。

- 传输层、握手、broker、LAN 发现与客户端联机模块见 [`09-network.md`](09-network.md)
- 回合状态机与同时回合制分组规则见 [`14-turn.md`](14-turn.md)
- 地址统一为 **ELF vaddr**（Ghidra 地址 = ELF vaddr + `0x100000`）。

---

## 1. 线格式总则

- **外层编码**：TCP 对局与 broker 会话均采用 **`u16` 大端长度 + UTF-8 JSON 负载**（长度不含 2 字节帧头，写上限 `0xffff`，读上限 `0x1000`）〔逐位 + 观测〕。
- **单键外部标签**：每条事件序列化为 `{"<EventName>":{...}}`，`<EventName>` 为 CamelCase 变体名（区分大小写）；空体事件序列化为 `{"<EventName>":{}}`〔逐位 + 观测〕。
- 〔观测〕Rust 事件对象占 `0x48` 字节。大部分变体在 `+0` 写 `0x8000_0000_0000_0000 | tag`。`GameInfo` 的逻辑编号是 62，但 `+0` 可见字符串容量。首份官服 `GameInfo` 经 Linux `0x5041b0` 解码后该字为 9。线上 JSON 使用 CamelCase 变体名。
- **字段顺序**：所有 64 个有字段事件的 `Serialize::serialize_field` 调用序与 `Deserialize` 字段数立即数、以及实机抓包键序完全一致（无 `rename` 或 `skip_serializing_if`）〔逐位 + 观测〕。
- **结构统计**：**74 个事件 = 64 个有字段事件 + 10 个空体事件**；`.rodata` 中的 67 条 `struct <Name> with N elements` 文案 = 64 个有字段事件 + 3 个嵌套负载结构体（`GameInfo` / `GraphwarColor` / `EventInfo`）〔逐位〕。

---

### 1.1 发送字节与接收舍入

〔逐位〕对 1,717 条官服帧，发送侧将捕获的十进制字段按最近的 `f64` 还原后，序列化均与捕获原文一致。接收侧运行 Linux `0x5041b0 → 0x504500`，1,693 帧原样返回，24 帧的 26 个浮点字段被改写。复原端用 `serde_json` 默认浮点读取路径，与原版重编码逐字节一致。

〔观测〕`FunctionPoints` 的裁剪使用解码后的 `end_x`。原式和修正式都能保留，采样用修正式。缺少函数记录或队伍时不写点列，存在记录且裁剪结果为空时会写入空向量。复跑与边界样例见[验证 §28](06-verification.md#28-收包舍入与客户端点列)。

## 2. 74 个事件权威目录（按判别值升序）

类型记号：`str|null` = `Option<String>`，`i64|null` = `Option<i64>`，`enum(str)` = 线上序列化为字符串的枚举（完整值域见 §4）。
“实机流量”列指该事件是否已在 401 份冻结回放或官服实机抓包（`fixtures/protocol_live_frames.jsonl`，1,717 帧）中观测到真实报文；全部 74 行的键名与键序均已从二进制 `Serialize` 逐位核对（`tools/wire_fields.py --verify`、`tools/protocol_recount.py`）。

| Tag | 线上事件名 | 内部事件名（`0x3d38f0`） | 线上字段（按序列化顺序） | 证据等级 |
|---:|---|---|---|---|
| 0 | `Tick` | `tick_event` | `current_tick`: i64 | 逐位（无抓包） |
| 1 | `TickRequest` | `tick_request_event` | `{}` | 逐位 + 观测 |
| 2 | `TickReply` | `tick_reply_event` | `current_tick`: i64 | 逐位 + 观测 |
| 3 | `Subscribe` | `subscribe_event` | `subscriber_id`: i64, `subscribed_event_type`: str | 逐位（无抓包） |
| 4 | `NewConnectionRequest` | `new_connection_request_event` | `major_version`: str, `minor_version`: str | 逐位 + 观测 |
| 5 | `NewConnection` | `new_connection_event` | `connection_id`: i64 | 逐位 + 观测 |
| 6 | `ConnectionRemoved` | `connection_removed_event` | `connection_id`: i64, `reason`: str\|null | 逐位（无抓包） |
| 7 | `ConnectedToServer` | `connected_to_server_event` | `connection_id`: i64 | 逐位（无抓包） |
| 8 | `NewPlayerRequest` | `new_player_request_event` | `connection_id`: i64 | 逐位 + 观测 |
| 9 | `NewBotRequest` | `new_bot_request_event` | `connection_id`: i64, `level`: i64 | 逐位 + 观测 |
| 10 | `BotAdded` | `bot_added_event` | `connection_id`: i64, `player_id`: i64, `level`: i64 | 逐位 + 观测 |
| 11 | `ChangeTeamRequest` | `change_team_request_event` | `player_id`: i64 | 逐位（无抓包） |
| 12 | `RemovePlayerRequest` | `remove_player_request_event` | `player_id`: i64 | 逐位（无抓包） |
| 13 | `PlayerInfo` | `player_info_event` | `player_id`: i64, `connection_id`: i64 | 逐位 + 观测 |
| 14 | `EntityRemoved` | `entity_removed_event` | `entity_id`: i64 | 逐位 + 观测 |
| 15 | `SoldierInfo` | `soldier_info_event` | `soldier_id`: i64, `player_id`: i64 | 逐位 + 观测 |
| 16 | `AddSoldierRequest` | `add_soldier_request_event` | `player_id`: i64 | 逐位（无抓包） |
| 17 | `RemoveSoldierRequest` | `remove_soldier_request_event` | `player_id`: i64 | 逐位（无抓包） |
| 18 | `AxisModeChangeRequest` | `axis_mode_change_request_event` | `{}` | 逐位（无抓包） |
| 19 | `FunctionModeChangeRequest` | `function_mode_change_request_event` | `{}` | 逐位（无抓包） |
| 20 | `TurnModeChangeRequest` | `turn_mode_change_request_event` | `{}` | 逐位 + 观测 |
| 21 | `TimeModeChangeRequest` | `time_mode_change_request_event` | `{}` | 逐位 + 观测 |
| 22 | `GameNameRequest` | `game_name_request_event` | `game_name`: str | 逐位 + 观测 |
| 23 | `TargetInfo` | `target_info_event` | `target_id`: i64 | 逐位 + 观测 |
| 24 | `TeamInfo` | `team_info_event` | `entity_id`: i64, `team`: enum(str) | 逐位 + 观测 |
| 25 | `RemoveTeam` | `remove_team_event` | `entity_id`: i64 | 逐位 + 观测 |
| 26 | `PosInfo` | `pos_info_event` | `entity_id`: i64, `pos_x`: f64, `pos_y`: f64, `radius`: f64 | 逐位 + 观测 |
| 27 | `LifeInfo` | `life_info_event` | `entity_id`: i64, `alive`: bool | 逐位 + 观测 |
| 28 | `LifeQueuedDeath` | `life_queued_death_event` | `entity_id`: i64, `tick`: i64 | 逐位 + 观测 |
| 29 | `GameNameInfo` | `game_name_info_event` | `game_name`: str | 逐位 + 观测 |
| 30 | `GameStateInfo` | `game_state_info_event` | `game_state`: enum(str) | 逐位 + 观测 |
| 31 | `GameStartRequest` | `game_start_request_event` | `{}` | 逐位 + 观测 |
| 32 | `FunctionFireRequest` | `function_fire_request_event` | `player_id`: i64 | 逐位 + 观测 |
| 33 | `FunctionFire` | `function_fire_event` | `soldier_id`: i64 | 逐位 + 观测 |
| 34 | `FunctionUpdateRequest` | `function_update_request_event` | `player_id`: i64, `function`: str | 逐位 + 观测 |
| 35 | `FunctionInfo` | `function_info_event` | `owner_id`: i64, `function`: str, `corrected_function`: str\|null | 逐位 + 观测 |
| 36 | `FunctionActive` | `function_active_event` | `owner_id`: i64, `active_tick`: i64 | 逐位 + 观测 |
| 37 | `FunctionPoints` | `function_points_event` | `owner_id`: i64, `start_x`: f64, `start_y`: f64, `end_x`: f64 | 逐位 + 观测 |
| 38 | `FunctionsCalculated` | `functions_calculated_event` | `{}` | 逐位 + 观测 |
| 39 | `ClearObstacles` | `clear_obstacles_event` | `{}` | 逐位 + 观测 |
| 40 | `AddObstacle` | `add_obstacle_event` | `pos_x`: f64, `pos_y`: f64, `radius`: f64 | 逐位 + 观测 |
| 41 | `DestroyObstacle` | `destroy_obstacle_event` | `pos_x`: f64, `pos_y`: f64, `radius`: f64 | 逐位 + 观测 |
| 42 | `QueueDestroyObstacle` | `queue_destroy_obstacle_event` | `pos_x`: f64, `pos_y`: f64, `radius`: f64, `tick`: i64 | 逐位 + 观测 |
| 43 | `TurnInfo` | `turn_info_event` | `player_id`: i64, `soldier_id`: i64 | 逐位 + 观测 |
| 44 | `EffectInfo` | `effect_info_event` | `effect_id`: i64, `pos_x`: f64, `pos_y`: f64, `effect_type`: enum(str), `start_tick`: i64 | 逐位 + 观测 |
| 45 | `AxisModeInfo` | `axis_mode_info_event` | `axis_mode`: enum(str) | 逐位 + 观测 |
| 46 | `FunctionModeInfo` | `function_mode_info_event` | `function_mode`: enum(str) | 逐位 + 观测 |
| 47 | `TurnModeInfo` | `turn_mode_info_event` | `turn_mode`: enum(str) | 逐位 + 观测 |
| 48 | `TimeModeInfo` | `time_mode_info_event` | `time_mode`: enum(str) | 逐位 + 观测 |
| 49 | `EndOfTurnInfo` | `end_of_turn_info_event` | `end_of_turn_tick`: i64, `time_mode`: enum(str) | 逐位 + 观测 |
| 50 | `SkinGraphicsRequest` | `skin_graphics_request_event` | `entity_id`: i64, `graphics_str`: str | 逐位 + 观测 |
| 51 | `SkinGraphicsInfo` | `skin_graphics_info_event` | `entity_id`: i64, `graphics_str`: str | 逐位 + 观测 |
| 52 | `FaceGraphicsRequest` | `face_graphics_request_event` | `entity_id`: i64, `graphics_str`: str | 逐位 + 观测 |
| 53 | `FaceGraphicsInfo` | `face_graphics_info_event` | `entity_id`: i64, `graphics_str`: str | 逐位 + 观测 |
| 54 | `HatGraphicsRequest` | `hat_graphics_request_event` | `entity_id`: i64, `graphics_str`: str | 逐位 + 观测 |
| 55 | `HatGraphicsInfo` | `hat_graphics_info_event` | `entity_id`: i64, `graphics_str`: str | 逐位 + 观测 |
| 56 | `EntityEffectInfo` | `entity_effect_info_event` | `entity_id`: i64, `effect_type`: enum(str) | 逐位 + 观测 |
| 57 | `TurnLimitInfo` | `turn_limit_info_event` | `turn_limit`: i64\|null | 逐位 + 观测 |
| 58 | `TurnCountInfo` | `turn_count_info_event` | `turn_count`: i64 | 逐位 + 观测 |
| 59 | `NameRequest` | `name_request_event` | `entity_id`: i64, `name`: str | 逐位 + 观测 |
| 60 | `NameInfo` | `name_info_event` | `entity_id`: i64, `name`: str | 逐位 + 观测 |
| 61 | `ColorInfo` | `color_info_event` | `entity_id`: i64, `color`: `GraphwarColor` | 逐位 + 观测 |
| 62 | `GameInfo` | `game_info_event` | `game_info`: `GameInfo` | 逐位 + 观测 |
| 63 | `GameHeartbeat` | `game_heartbeat_event`（无订阅分支） | `{}` | 逐位（无抓包） |
| 64 | `GameRemoved` | `game_removed_event` | `game_address`: str | 逐位 + 观测 |
| 65 | `VersionInfo` | `version_info_event`（无订阅分支） | `version`: str, `system`: str | 逐位 + 观测 |
| 66 | `RankRequest` | `rank_request_event` | `entity_id`: i64, `rank`: i64\|null | 逐位 + 观测 |
| 67 | `RankInfo` | `rank_info_event` | `entity_id`: i64, `rank`: i64\|null | 逐位 + 观测 |
| 68 | `LockRequest` | `lock_request_event` | `lock`: bool | 逐位 + 观测 |
| 69 | `LockInfo` | `lock_info_event` | `lock`: bool | 逐位 + 观测 |
| 70 | `ChatMessageRequest` | `chat_message_request_event` | `entity_id`: i64, `message`: str | 逐位 + 观测 |
| 71 | `ChatMessage` | `chat_message_event` | `entity_id`: i64, `message`: str | 逐位 + 观测 |
| 72 | `BanConnectionRequest` | `ban_connection_request_event` | `player_connection_id`: i64, `leader_connection_id`: i64 | 逐位（无抓包） |
| 73 | `ClearBansRequest` | `clear_bans_request_event` | `{}` | 逐位（无抓包） |

**判别值来源**：
- `0..=73` 中除 `63`/`65` 外的 72 条均由 `GraphwarEventHandler::subscribe_to_event`（`0x3d38f0`）的长度跳表与 SIMD 比较指令逐位解出（`tools/event_tags.py`）〔逐位〕；
- `63 = GameHeartbeat`、`65 = VersionInfo` 以及总变体数 `74` 由 x86 `.data.rel.ro 0x961608` 的 `VARIANTS: [&str; 74]` 与 arm64 `GraphwarEvent::serialize`（`0x4695ac`）的 74 格跳转表双重定死（`tools/event_tags_arm64.py --verify`）〔逐位〕。
- 另有 `0x3d3660` 处出现 `0x8000_0000_0000_004a`（74），它属于 `HashMap` 内部哨兵键而非 `GraphwarEvent` 变体。

---

## 3. 三个嵌套负载结构体

| 结构体 | 线上字段（按序列化顺序） | 使用位置 | 证据等级 |
|---|---|---|---|
| `GameInfo` | `room_name`, `game_state`, `current_player_count`, `address`, `axis_mode`, `function_mode`, `turn_mode`, `time_mode`, `locked` | `GameInfo.game_info` 以及 LAN UDP 裸广播对象 | 逐位 + 观测 |
| `GraphwarColor` | `r`, `g`, `b`（`u8`） | `ColorInfo.color`（`0x464c00`） | 逐位 + 观测 |
| `EventInfo` | `event`, `tick`（内存 `+0x00` `GraphwarEvent` 0x48 B、`+0x48` `tick: u32`，步长 `0x50`） | 回放文件 JSONL 行结构（`src/graphwar_game_recorder.rs`） | 逐位 |

注：`GameInfo` 的锁定字段名是 `locked`，而 `LockRequest` / `LockInfo` 的字段名是 `lock`，两者不同。

---

## 4. 七个线上字符串枚举的完整值域

通过扫描全 `.text` 中 `serde::de::Error::unknown_variant` 的 `VARIANTS` 表指针与长度立即数，确认全库仅存在 8 张 serde 枚举表（`GraphwarEvent` + 下表 7 个值枚举），并已与 arm64 `Serialize`/`visit_str` 逐项交叉核对（`tools/wire_enums.py --verify`）〔逐位〕：

| 枚举 | 线上字段 | 变体数 | 判别值 → 线上名称（声明顺序） |
|---|---|---:|---|
| `AxisMode` | `axis_mode` | 4 | `0 NoAxis` · `1 OnlyMain` · `2 EveryFive` · `3 EveryUnit` |
| `FunctionMode` | `function_mode` | 2 | `0 NormalFunction` · `1 DiffEqFunction` |
| `TurnMode` | `turn_mode` | 2 | `0 SequentialTurns` · `1 SimultaneousTurns` |
| `TimeMode` | `time_mode` | 6 | `0 Timer30s` · `1 Timer1m` · `2 Timer2m` · `3 Timer3m` · `4 Timer5m` · `5 TimerInf` |
| `GraphwarGameState` | `game_state` | 8 | `0 Connecting` · `1 Setup` · `2 WaitingForFunctions` · `3 CalculatingResults` · `4 SynchronizingResults` · `5 ExecutingResults` · `6 EndingGame` · `7 Disconnected` |
| `GraphwarTeam` | `team` | 2 | `0 Team1` · `1 Team2` |
| `EffectType` | `effect_type` | 4 | `0 ExplosionEffect` · `1 DeathEffect` · `2 SparkEffect` · `3 AshEffect` |

注：`EndingGame` 是 `GraphwarGameState` 的一个取值（通过 `GameStateInfo` 发送），不是独立事件名。

---

## 5. `EffectInfo`(44) 的双生产者语义

`EffectInfo` 的 `(pos_x, pos_y)` 依 `effect_type` 来自两条不同数据源（`GraphwarGameStateManager::execute_results` 内）〔逐位 + 观测〕：

| 生产站点 | `effect_type` | `pos` 来源 | 回放与 `PosInfo` 一致率 |
|---|---|---|---|
| 站点 A（`0x4729d6`） | 恒为 `0`（`ExplosionEffect`） | 本进程采样点数组末元素（`0x472865 movdqu xmm0,[rdx+rcx-0x10]`） | 4.3%（55/1290） |
| 站点 B（`0x472e4d`） | `DeathEffect` / `SparkEffect` / `AshEffect` | `PlanePosManager` 实体站位表（`[rsp+0xc0]`） | Death 96.8%，Spark/Ash 100% |

因此 `ExplosionEffect` 与同批 `DestroyObstacle` 的坐标是发送方本地点数组末点，而死亡/火花/灰烬特效坐标来自实体站位表。

---

## 6. 单回合标准报文顺序（顺回合）

实机抓包观测到的一个完整顺回合序列如下〔观测〕：

```text
TurnInfo{player_id, soldier_id}
EndOfTurnInfo{end_of_turn_tick, time_mode}
GameStateInfo{game_state: "WaitingForFunctions"}
  …（客户端发送 FunctionUpdateRequest / FunctionFireRequest）…
FunctionInfo{owner_id, function, corrected_function: null}
FunctionFire{soldier_id}
GameStateInfo{game_state: "CalculatingResults"}
FunctionInfo{owner_id, function, corrected_function: "<f> ± <c>"}
FunctionPoints{owner_id, start_x, start_y, end_x}
GameStateInfo{game_state: "SynchronizingResults"}
[LifeQueuedDeath{entity_id, tick} + EffectInfo(DeathEffect)]*
[QueueDestroyObstacle{pos_x, pos_y, radius: 0.5, tick}]
FunctionActive{owner_id, active_tick}
EffectInfo(ExplosionEffect)
GameStateInfo{game_state: "ExecutingResults"}
  …（若干 TickReply；到达计划 tick 后触发 LifeInfo{alive: false} / DestroyObstacle）…
TurnCountInfo{turn_count}
  （若满足终局条件 → GameStateInfo{game_state: "EndingGame"}）
```

同时回合制的批内分组与排序见 [`14-turn.md`](14-turn.md) §3.2。

---

## 7. 实机抓包与静态扫描说明

- **官服与本地实机抓包**：`fixtures/protocol_live_frames.jsonl`（1,717 条去重真帧）覆盖了 `LockRequest/Info`、`ChatMessageRequest/Info`、`GameRemoved`、`GameStateInfo("EndingGame")` 等事件，与 `WIRE_SPEC` 0 差异〔观测〕。
- **仍无真实流量的 12 个事件**：`Tick`(0)、`Subscribe`(3)、`ConnectionRemoved`(6)、`ConnectedToServer`(7)、`ChangeTeamRequest`(11)、`RemovePlayerRequest`(12)、`AddSoldierRequest`(16)、`RemoveSoldierRequest`(17)、`AxisModeChangeRequest`(18)、`FunctionModeChangeRequest`(19)、`GameHeartbeat`(63)、`BanConnectionRequest`(72)、`ClearBansRequest`(73)（其中 `GameHeartbeat` 在当前二进制中无发送调用点；`Ban`/`ClearBans` 在客户端 UI 中无入口）。
- **静态 tag 物化扫描**：`tools/addr_probe.py tags` 支持全部 5 种 LLVM tag word 构造形态（`i64::MAX + add/inc`、直接 `movabs 0x8000..|n`、形态③再修饰 `add/or/inc/lea`、`2^63 + add/or/inc/lea`），在 Linux x86-64 目标上统计 3,379 处站点 / 66 个非空 tag 桶（`fixtures/tag_counts91.tsv`、`fixtures/tag_sites91.tsv`）。

验证命令：

```bash
$PWD/.reference/venv/bin/python tools/wire_fields.py --verify
$PWD/.reference/venv/bin/python tools/wire_enums.py --verify
$PWD/.reference/venv/bin/python tools/event_tags_arm64.py --verify
$PWD/.reference/venv/bin/python tools/protocol_recount.py --controls
CARGO_HOME=$PWD/.reference/cargo-home CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target \
  cargo test --offline --test wire_format --test events
```
