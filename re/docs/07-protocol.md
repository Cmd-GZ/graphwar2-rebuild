# 07 · 事件协议与线格式

联机通信（客户端 ↔ 服务端、客户端/房主 ↔ broker、局域网发现）与游戏内部事件总线共用同一套事件体系：`enum GraphwarEvent`（共 **74** 个变体，判别值 `0..=73`）。本篇记录线格式规则、全部 74 个事件的字段与判别值、7 个字符串枚举的完整值域、实机抓包验证结果，以及单回合典型报文序列。

- 内部队列的 74 种事件、暂存顺序与连接请求转发见[验证 §108](06-verification.md#108-共享事件队列与原样转发)。
- 订阅名、回调编号和投递期间的借用见[验证 §109](06-verification.md#109-订阅键与回调投递)。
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

### 1.2 解码器接受的范围

〔逐位〕Linux、Android、Windows 和 macOS 的原版库分别运行同一组 1,454 个输入，详见[验证 §29](06-verification.md#29-事件类型与内存布局)与[验证 §111](06-verification.md#111-各端事件解码与空值)。64 种有字段的事件在复制首个字段后均被拒绝。74 种事件都接受多出的陌生字段，重编码时去掉它。按字段顺序写成数组也能读入，例如 `{"Tick":[1]}` 被重编码为 `{"Tick":{"current_tick":1}}`。空体能读 `[]`，事件体直接写成 `null` 均被拒绝。

〔逐位〕62 个整数位置含 3 处可选整数，计入 `GameInfo.current_player_count`，不含颜色分量。它们均接受 `0`、`2147483648` 和 `4294967295`，拒绝 `-1`、`4294967296`、`1.0`、`true` 和 `"1"`。RGB 各分量接受 0 和 255，拒绝负一和 256。下列五处可以缺键，也可以显式传 `null`，两者重编码都写出带键的 `null`。

- `ConnectionRemoved.reason` 和 `FunctionInfo.corrected_function` 是可选字符串。
- `TurnLimitInfo.turn_limit`、`RankRequest.rank` 和 `RankInfo.rank` 是可选无符号整数。

〔观测〕`GameInfo.address` 和 `GameRemoved.game_address` 线上都是带端口的字符串。原版接受 `127.0.0.1:0`、`192.0.2.1:65535`、`[::1]:9876` 和带数字作用域的 IPv6，拒绝缺端口、端口 65536、`localhost:9876` 和 `[::1%eth0]:9`。复原端采用 `SocketAddr`。这些结果只证明解码器的接受范围，不表示房间可达或服务端允许具体操作。

## 2. 74 个事件权威目录（按判别值升序）

类型记号：`str|null` = `Option<String>`，`u32|null` = `Option<u32>`，`enum(str)` = 线上序列化为字符串的枚举（完整值域见 §4）。
〔观测〕事件名按首次能证明它出现的样本分组。表中“逐位 + 观测”指 1,717 帧去重抓包已收录。另标“旧抓包”的见于早期对局，“仅回放”只证明在 401 份冻结回放中出现。“样本未见”限于这三份语料。来源和计数见[证据复算](06-verification.md#266-本地订阅键与连接转发名单)。

全部 74 行的键名与键序均已从二进制 `Serialize` 逐位核对（`re/tools/wire_fields.py --verify`、`re/tools/protocol_recount.py`）。

| Tag | 线上事件名 | 内部事件名（`0x3d38f0`） | 线上字段（按序列化顺序） | 证据等级 |
|---:|---|---|---|---|
| 0 | `Tick` | `tick_event` | `current_tick`: u32 | 逐位（样本未见） |
| 1 | `TickRequest` | `tick_request_event` | `{}` | 逐位 + 观测 |
| 2 | `TickReply` | `tick_reply_event` | `current_tick`: u32 | 逐位 + 观测 |
| 3 | `Subscribe` | `subscribe_event` | `subscriber_id`: u32, `subscribed_event_type`: str | 逐位（样本未见） |
| 4 | `NewConnectionRequest` | `new_connection_request_event` | `major_version`: str, `minor_version`: str | 逐位 + 观测 |
| 5 | `NewConnection` | `new_connection_event` | `connection_id`: u32 | 逐位 + 观测 |
| 6 | `ConnectionRemoved` | `connection_removed_event` | `connection_id`: u32, `reason`: str\|null | 逐位（样本未见） |
| 7 | `ConnectedToServer` | `connected_to_server_event` | `connection_id`: u32 | 逐位（样本未见） |
| 8 | `NewPlayerRequest` | `new_player_request_event` | `connection_id`: u32 | 逐位 + 观测 |
| 9 | `NewBotRequest` | `new_bot_request_event` | `connection_id`: u32, `level`: u32 | 逐位 + 观测 |
| 10 | `BotAdded` | `bot_added_event` | `connection_id`: u32, `player_id`: u32, `level`: u32 | 逐位 + 观测 |
| 11 | `ChangeTeamRequest` | `change_team_request_event` | `player_id`: u32 | 逐位（样本未见） |
| 12 | `RemovePlayerRequest` | `remove_player_request_event` | `player_id`: u32 | 逐位（样本未见） |
| 13 | `PlayerInfo` | `player_info_event` | `player_id`: u32, `connection_id`: u32 | 逐位 + 观测 |
| 14 | `EntityRemoved` | `entity_removed_event` | `entity_id`: u32 | 逐位 + 观测 |
| 15 | `SoldierInfo` | `soldier_info_event` | `soldier_id`: u32, `player_id`: u32 | 逐位 + 观测 |
| 16 | `AddSoldierRequest` | `add_soldier_request_event` | `player_id`: u32 | 逐位（样本未见） |
| 17 | `RemoveSoldierRequest` | `remove_soldier_request_event` | `player_id`: u32 | 逐位（样本未见） |
| 18 | `AxisModeChangeRequest` | `axis_mode_change_request_event` | `{}` | 逐位（样本未见） |
| 19 | `FunctionModeChangeRequest` | `function_mode_change_request_event` | `{}` | 逐位（样本未见） |
| 20 | `TurnModeChangeRequest` | `turn_mode_change_request_event` | `{}` | 逐位 + 观测（旧抓包） |
| 21 | `TimeModeChangeRequest` | `time_mode_change_request_event` | `{}` | 逐位 + 观测（旧抓包） |
| 22 | `GameNameRequest` | `game_name_request_event` | `game_name`: str | 逐位 + 观测 |
| 23 | `TargetInfo` | `target_info_event` | `target_id`: u32 | 逐位 + 观测（仅回放） |
| 24 | `TeamInfo` | `team_info_event` | `entity_id`: u32, `team`: enum(str) | 逐位 + 观测 |
| 25 | `RemoveTeam` | `remove_team_event` | `entity_id`: u32 | 逐位 + 观测 |
| 26 | `PosInfo` | `pos_info_event` | `entity_id`: u32, `pos_x`: f64, `pos_y`: f64, `radius`: f64 | 逐位 + 观测 |
| 27 | `LifeInfo` | `life_info_event` | `entity_id`: u32, `alive`: bool | 逐位 + 观测 |
| 28 | `LifeQueuedDeath` | `life_queued_death_event` | `entity_id`: u32, `tick`: u32 | 逐位 + 观测 |
| 29 | `GameNameInfo` | `game_name_info_event` | `game_name`: str | 逐位 + 观测 |
| 30 | `GameStateInfo` | `game_state_info_event` | `game_state`: enum(str) | 逐位 + 观测 |
| 31 | `GameStartRequest` | `game_start_request_event` | `{}` | 逐位 + 观测 |
| 32 | `FunctionFireRequest` | `function_fire_request_event` | `player_id`: u32 | 逐位 + 观测 |
| 33 | `FunctionFire` | `function_fire_event` | `soldier_id`: u32 | 逐位 + 观测 |
| 34 | `FunctionUpdateRequest` | `function_update_request_event` | `player_id`: u32, `function`: str | 逐位 + 观测 |
| 35 | `FunctionInfo` | `function_info_event` | `owner_id`: u32, `function`: str, `corrected_function`: str\|null | 逐位 + 观测 |
| 36 | `FunctionActive` | `function_active_event` | `owner_id`: u32, `active_tick`: u32 | 逐位 + 观测 |
| 37 | `FunctionPoints` | `function_points_event` | `owner_id`: u32, `start_x`: f64, `start_y`: f64, `end_x`: f64 | 逐位 + 观测 |
| 38 | `FunctionsCalculated` | `functions_calculated_event` | `{}` | 逐位 + 观测 |
| 39 | `ClearObstacles` | `clear_obstacles_event` | `{}` | 逐位 + 观测 |
| 40 | `AddObstacle` | `add_obstacle_event` | `pos_x`: f64, `pos_y`: f64, `radius`: f64 | 逐位 + 观测 |
| 41 | `DestroyObstacle` | `destroy_obstacle_event` | `pos_x`: f64, `pos_y`: f64, `radius`: f64 | 逐位 + 观测 |
| 42 | `QueueDestroyObstacle` | `queue_destroy_obstacle_event` | `pos_x`: f64, `pos_y`: f64, `radius`: f64, `tick`: u32 | 逐位 + 观测 |
| 43 | `TurnInfo` | `turn_info_event` | `player_id`: u32, `soldier_id`: u32 | 逐位 + 观测 |
| 44 | `EffectInfo` | `effect_info_event` | `effect_id`: u32, `pos_x`: f64, `pos_y`: f64, `effect_type`: enum(str), `start_tick`: u32 | 逐位 + 观测 |
| 45 | `AxisModeInfo` | `axis_mode_info_event` | `axis_mode`: enum(str) | 逐位 + 观测 |
| 46 | `FunctionModeInfo` | `function_mode_info_event` | `function_mode`: enum(str) | 逐位 + 观测 |
| 47 | `TurnModeInfo` | `turn_mode_info_event` | `turn_mode`: enum(str) | 逐位 + 观测 |
| 48 | `TimeModeInfo` | `time_mode_info_event` | `time_mode`: enum(str) | 逐位 + 观测 |
| 49 | `EndOfTurnInfo` | `end_of_turn_info_event` | `end_of_turn_tick`: u32, `time_mode`: enum(str) | 逐位 + 观测 |
| 50 | `SkinGraphicsRequest` | `skin_graphics_request_event` | `entity_id`: u32, `graphics_str`: str | 逐位 + 观测 |
| 51 | `SkinGraphicsInfo` | `skin_graphics_info_event` | `entity_id`: u32, `graphics_str`: str | 逐位 + 观测 |
| 52 | `FaceGraphicsRequest` | `face_graphics_request_event` | `entity_id`: u32, `graphics_str`: str | 逐位 + 观测 |
| 53 | `FaceGraphicsInfo` | `face_graphics_info_event` | `entity_id`: u32, `graphics_str`: str | 逐位 + 观测 |
| 54 | `HatGraphicsRequest` | `hat_graphics_request_event` | `entity_id`: u32, `graphics_str`: str | 逐位 + 观测 |
| 55 | `HatGraphicsInfo` | `hat_graphics_info_event` | `entity_id`: u32, `graphics_str`: str | 逐位 + 观测 |
| 56 | `EntityEffectInfo` | `entity_effect_info_event` | `entity_id`: u32, `effect_type`: enum(str) | 逐位 + 观测 |
| 57 | `TurnLimitInfo` | `turn_limit_info_event` | `turn_limit`: u32\|null | 逐位 + 观测（仅回放） |
| 58 | `TurnCountInfo` | `turn_count_info_event` | `turn_count`: u32 | 逐位 + 观测 |
| 59 | `NameRequest` | `name_request_event` | `entity_id`: u32, `name`: str | 逐位 + 观测 |
| 60 | `NameInfo` | `name_info_event` | `entity_id`: u32, `name`: str | 逐位 + 观测 |
| 61 | `ColorInfo` | `color_info_event` | `entity_id`: u32, `color`: `GraphwarColor` | 逐位 + 观测 |
| 62 | `GameInfo` | `game_info_event` | `game_info`: `GameInfo` | 逐位 + 观测 |
| 63 | `GameHeartbeat` | `game_heartbeat_event`（无订阅分支） | `{}` | 逐位（样本未见） |
| 64 | `GameRemoved` | `game_removed_event` | `game_address`: SocketAddr（字符串） | 逐位 + 观测 |
| 65 | `VersionInfo` | `version_info_event`（无订阅分支） | `version`: str, `system`: str | 逐位 + 观测（旧抓包） |
| 66 | `RankRequest` | `rank_request_event` | `entity_id`: u32, `rank`: u32\|null | 逐位 + 观测 |
| 67 | `RankInfo` | `rank_info_event` | `entity_id`: u32, `rank`: u32\|null | 逐位 + 观测 |
| 68 | `LockRequest` | `lock_request_event` | `lock`: bool | 逐位 + 观测 |
| 69 | `LockInfo` | `lock_info_event` | `lock`: bool | 逐位 + 观测 |
| 70 | `ChatMessageRequest` | `chat_message_request_event` | `entity_id`: u32, `message`: str | 逐位 + 观测 |
| 71 | `ChatMessage` | `chat_message_event` | `entity_id`: u32, `message`: str | 逐位 + 观测 |
| 72 | `BanConnectionRequest` | `ban_connection_request_event` | `player_connection_id`: u32, `leader_connection_id`: u32 | 逐位（样本未见） |
| 73 | `ClearBansRequest` | `clear_bans_request_event` | `{}` | 逐位（样本未见） |

**判别值来源**：
- `0..=73` 中除 `63`/`65` 外的 72 条均由 `GraphwarEventHandler::subscribe_to_event`（`0x3d38f0`）的长度跳表与 SIMD 比较指令逐位解出（`re/tools/event_tags.py`）〔逐位〕；
- `63 = GameHeartbeat`、`65 = VersionInfo` 以及总变体数 `74` 由 x86 `.data.rel.ro 0x961608` 的 `VARIANTS: [&str; 74]` 与 arm64 `GraphwarEvent::serialize`（`0x4695ac`）的 74 格跳转表双重定死（`re/tools/event_tags_arm64.py --verify`）〔逐位〕。
- 〔观测〕63 和 65 能入队和出队，没有对应订阅名。直接订阅 `game_heartbeat_event` 或 `version_info_event` 会在取号前触发显式 panic。重复订阅有效名字会分别取得编号，实际按内表桶序回调。
- 〔观测〕`0x3d3656..0x3d3660` 构造 `0x8000_0000_0000_004a`。队列取出 72 字节后，`0x3d37e8` 将首字与该常量比较，相等直接跳向 `0x3d38be` 返回。继续执行才会在 `0x3d3824..0x3d3839` 把非负首字归到 62，随后检查订阅表并计算哈希。Linux 解码失败也返回同一首字。macOS 解码失败返回全 1。把 74 当成哈希表键或额外事件名都会误解这里的控制流。

---

## 3. 三个嵌套负载结构体

| 结构体 | 线上字段（按序列化顺序） | 使用位置 | 证据等级 |
|---|---|---|---|
| `GameInfo` | `room_name`, `game_state`, `current_player_count`, `address`, `axis_mode`, `function_mode`, `turn_mode`, `time_mode`, `locked` | `GameInfo.game_info` 以及 LAN UDP 裸广播对象 | 逐位 + 观测 |
| `GraphwarColor` | `r`, `g`, `b`（`u8`） | `ColorInfo.color`（`0x464c00`） | 逐位 + 观测 |
| `EventInfo` | `event`, `tick`（内存 `+0x00` `GraphwarEvent` 0x48 B、`+0x48` `tick: u32`，步长 `0x50`） | 回放文件 JSONL 行结构（`src/graphwar_game_recorder.rs`） | 逐位 |

注：`GameInfo` 的锁定字段名是 `locked`，而 `LockRequest` / `LockInfo` 的字段名是 `lock`，两者不同。

〔观测〕`GameInfo` 在事件内从偏移 0 开始，内存位置与 JSON 键序不同。房名起于 0，地址起于 24，人数在 56。随后 60 至 65 依次为函数模式、回合模式、锁、坐标轴模式、时间模式和游戏状态。地址内部的 IPv4 样本以 0 开头，IP 和端口在相对偏移 2 和 6。IPv6 样本以 1 开头，IP 在 4，流信息、作用域编号和端口在 20、24 和 28。`GameRemoved` 的地址从事件偏移 8 开始。

---

## 4. 七个线上字符串枚举的完整值域

〔观测〕Linux 原版的 `unknown_variant` 入口 `0x3e7310` 有八处直接调用。各处引用一张名称表，分别对应 `GraphwarEvent` 与下表七个值枚举。扫描范围限于这种调用形式。〔逐位〕名称和序号已与 arm64 交叉核对，复跑 `re/tools/wire_enums.py --verify`。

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

〔观测〕例如 `team` 的值写成 `"Team1"`、`"\u0054eam1"` 或 `{"Team1":null}` 都能读入，重新编码均为 `"Team1"`。小写 `"team1"` 和 `{"Team1":0}` 均被拒绝。事件名也区分大小写。`{"Tick":[5]}` 这种按位置传参的形式要满足字段个数。原版检查所用的 `Tick` 数值及其他事件的样本见[验证 §142](06-verification.md#142-协议枚举与事件载荷分派)。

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

- **官服与本地实机抓包**：`re/fixtures/protocol_live_frames.jsonl`（1,717 条去重真帧）覆盖了 `LockRequest/Info`、`ChatMessageRequest/Info`、`GameRemoved`、`GameStateInfo("EndingGame")` 等事件，与 `WIRE_SPEC` 0 差异〔观测〕。
- 〔观测〕去重抓包中有 56 种。[早期对局记录](../fixtures/protocol_match.jsonl)第 16、17、83 行补上 `TimeModeChangeRequest`、`TurnModeChangeRequest` 和 `VersionInfo`。第 81、82 行是局域网房间广播，不计入 74 种事件。回放再补上 `TargetInfo`（254 条）与 `TurnLimitInfo`（21 条）。合计 61 种。
- **三份样本均未见的 13 种事件**为 `Tick`(0)、`Subscribe`(3)、`ConnectionRemoved`(6)、`ConnectedToServer`(7)、`ChangeTeamRequest`(11)、`RemovePlayerRequest`(12)、`AddSoldierRequest`(16)、`RemoveSoldierRequest`(17)、`AxisModeChangeRequest`(18)、`FunctionModeChangeRequest`(19)、`GameHeartbeat`(63)、`BanConnectionRequest`(72)、`ClearBansRequest`(73)。
- 〔观测〕未收录的事件仍可能出现在其他路径。Windows 2.0.60 的[房间提供端](06-verification.md#133-提供端的房间数量和心跳)会在轮询中检查是否已过 10 秒并发送 `GameHeartbeat`。`BanConnectionRequest` 和 `ClearBansRequest` 在客户端 UI 中未见入口。`Subscribe` 可编解码，四平台的[连接转发名单](06-verification.md#266-本地订阅键与连接转发名单)都没登记它。
- **静态 tag 物化扫描**：`re/tools/addr_probe.py tags` 支持全部 5 种 LLVM tag word 构造形态（`i64::MAX + add/inc`、直接 `movabs 0x8000..|n`、形态③再修饰 `add/or/inc/lea`、`2^63 + add/or/inc/lea`），在 Linux x86-64 目标上统计 3,379 处站点 / 66 个非空 tag 桶（`re/fixtures/tag_counts91.tsv`、`re/fixtures/tag_sites91.tsv`）。

验证命令：

```bash
$PWD/.reference/venv/bin/python re/tools/wire_fields.py --verify
$PWD/.reference/venv/bin/python re/tools/wire_enums.py --verify
$PWD/.reference/venv/bin/python re/tools/event_tags_arm64.py --verify
$PWD/.reference/venv/bin/python re/tools/protocol_recount.py --controls
CARGO_HOME=$PWD/.reference/cargo-home CARGO_TARGET_DIR=$PWD/.reference/cargo-home/target \
  cargo test --offline --test wire_format --test events
```
