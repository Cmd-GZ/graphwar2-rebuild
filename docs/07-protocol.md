# 07 · 事件协议（联机与玩法状态机）

联机部分整个建立在同一个事件枚举上：客户端与服务端、服务端与 broker、局域网广播，
都在收发 `Event`。本章还原它的**形状**。

> **本轮已把字段名与字段顺序定死。** 办法不是猜、也不是 `strings`：
> `#[derive(Serialize)]` 生成的代码**就是**线格式的定义 —— `serialize_field("键名", 值)`
> 的**调用顺序就是线上键序**，键名是 `.rodata` 里的 `&'static str`（`lea rsi,[rip+X]` +
> `mov edx,<len>`，**不以 NUL 结尾**，所以 `strings` 会把相邻字面量粘成一条、搜不到）。
> 复现：`../.venv/bin/python tools/wire_fields.py --verify`；
> 验收：`tests/wire_format.rs`。详见 §3。

证据来源：`.rodata` 里的 serde 字段名表（`0x1bbxxx` / `0x1c5xxx`）、
`struct XxxEvent with N elements` 错误串，以及**每个事件的 `Serialize` 实现本体**。
这些都是**观测/逐位**；**线格式已证实是 JSON**（`serde_json`，见 §3.2），语义仍部分未知（§5）。

## 1. 传输线索（观测）

| 字符串 | 含义推断 |
|---|---|
| `127.0.0.1:8080` | 本地/默认监听地址 |
| `https://graphwar.com/graphwar_II_ip.txt` | 从官网文本拉取全局服务器地址 |
| `ff02::1::` | IPv6 链路本地多播，局域网发现（`graphwar_lan_broadcaster_v6.rs`） |
| `Message too large` / `Message too long` / `Failed to write to tcp_stream.` | TCP + 长度上限 |
| `user://replays/` | 回放落盘路径 |
| `Failed to serialize event.` | 统一序列化入口 |

## 2. 枚举变体顺序（线格式 tag）

字符串表里这些名字**连续排列**，即 Rust `enum Event` 的声明顺序，也是 bincode 类
编码里的判别值顺序。

> ⚠️ **本节说的"顺序"是枚举 / 字段的声明顺序，和别的两处"顺序"不是一回事**，别混着引用：
> ① `docs/02` **§35.12b** 讲的是**函数顺序轴**（arm64 `.symtab` 排布 ⇒ x86 地址的定名证据：
> 族内 84% / 族外 11%，**块内性质，不能当全局准确率**）；② `docs/06` **§53** 讲的是**视觉帧对拍**
> （同一屏同一点击串下的像素差，三层判据）。三者唯一的共同点只是中文都写"顺序 / 对拍"。

```
TickRequest, TickReply, Subscribe, NewConnectionRequest, NewConnection,
ConnectionRemoved, ConnectedToServer, NewBotRequest, ChangeTeamRequest,
RemovePlayerRequest, PlayerInfo, EntityRemoved, SoldierInfo, AddSoldierRequest,
RemoveSoldierRequest, AxisModeChangeRequest, FunctionModeChangeRequest,
TurnModeChangeRequest, TimeModeChangeRequest, GameNameRequest, TargetInfo,
RemoveTeam, PosInfo, LifeQueuedDeath, GameNameInfo, GameStateInfo,
FunctionFireRequest, FunctionFire, FunctionUpdateRequest, FunctionInfo,
FunctionActive, FunctionPoints, FunctionsCalculated, ...
```

（尾部还有若干变体，字符串表未连续覆盖，未列全。）

## 3. 事件目录：74 个事件的线上形状（**权威表**）

### 3.1 怎么读这张表（第三方照着就能拼报文）

* **外层**是单键对象：`{"<事件名>":<体>}`。`<事件名>` 见下表第一列，**区分大小写**。
* **体**普通情况下是对象 `{…}`，字段**按表中顺序**出现。空体事件就是 `{}`。
* 传输层：TCP 每帧 = `u16 大端长度` + JSON 负载，**长度只算负载**（§1）。
* 判别值（tag）**不上线**：线路上的键是**名字**，不是数字。tag 列只用于和
  `src/events.rs` 对账（§7），第三方构造报文时**不需要**它。

### 3.2 这张表怎么来的（可复现）

`#[derive(Serialize)]` 里一次 `serialize_field` 被 LLVM 内联成三条连续指令：

```text
lea  rsi, [rip + 键名]     ; &'static str.ptr
mov  edx, LEN              ; &'static str.len（== 该字面量的真实字节数，这是自校验）
call <serialize_field 单态> ; 同一单态 ⇒ 同一值类型
```

⇒ **按地址顺序收 `lea rsi` 那一串 = 线上键序**。`serialize_struct("XxxEvent", N)` 的
名字在 `serde_json` 里**被丢掉**（只进错误串），所以线上看不到 `…Event`。
⚠️ **连 N 一起被丢掉**：`serde_json` 的 `serialize_struct(self, name, len)` 既不用 `name`
也不用 `len`，内联后 LLVM 把这两组立即数**当死代码删掉**（只剩一条 `mov byte ptr […], 0x7b`
直接写 `{`）⇒ **在 `Serialize` 侧搜 N 立即数是 0 命中，不是扫描器坏了**。
要拿 N 的立即数必须去**反序列化侧**：`deserialize_struct(self, name, fields, visitor)` 里
`fields.len` 没被 DCE（见下面 ①）。

三道交叉验证（`tools/wire_fields.py --verify` + `tools/protocol_recount.py`）：

| # | 验证 | 结果 |
|---|---|---|
| ① | 字段个数 == `Deserialize` 侧 `deserialize_struct(…, fields, …)` 的 `fields.len`**编译期立即数** N（旁证：`.rodata` 里 `struct <Name>Event with N elements` 的 N） | **64/64 有字段事件**（74 个事件里 10 个是空体，N=0）；另 3 个**非事件**负载结构体也对上 §3.4（`GameInfo` 9 / `GraphwarColor` 3 / `EventInfo` 2）⇒ N 串共 **67 条 = 64 + 3** |
| ② | `Deserialize` 的 `visit_map` 里能找到同名键的字节比较 | **67/67 全部字段**（2026-11-26 复核：**本轮未逐字段复测**，只重跑了上一轮工具的同一项自检，读数不变） |
| ③ | 真实抓包（`fixtures/protocol*.jsonl`）的键序 == 本表 | **48 种事件 + 1 条 LAN 广播，全部相同**（2026-11-26 复核：**本轮未复测**） |

`N` 串只有 **67** 条，而事件有 **74** 个 —— 两个差额方向相反，别混：
**74 = 64 有字段 + 10 空体**；**67 = 64 事件结构体 + 3 负载结构体**。
差的那 **10** 个是空体事件（`TickRequest`/`AxisModeChangeRequest`/`FunctionModeChangeRequest`/
`TurnModeChangeRequest`/`TimeModeChangeRequest`/`GameStartRequest`/`FunctionsCalculated`/
`ClearObstacles`/`GameHeartbeat`/`ClearBansRequest`）：**0 字段结构体不产出 `with N elements`
文案**，只有短形式 `struct <Name>Event`，所以它压根**没有** N 串 —— 不是缺数据。
逐事件的 `WIRE_SPEC / 实测 N / serialize_field 次数 / §3.3` 四列对照见
`fixtures/protocol_field_recount.tsv`（74 行，全 ✓）。

⚠️ **扫这 67 条时的坑（会得出 57 或 0）**：`.rodata` 里这些字面量**紧邻拼接、没有 NUL**，
措辞还互相重叠（`…with 1 element` 后面紧跟 `struct …`）。⇒ `strings(1)` 行扫描、
"整行必须匹配"的正则、以及**非重叠**的 `re.finditer` 都会漏计（`elements?` 会把下一个
字面量的 `struct` 的首字母 `s` 吃掉，导致后续匹配整体错位）。三种口径实测：
**`strings` 行扫描 0 条 / 朴素非重叠 57 条 / 重叠感知 67 条**（只有最后一条是权威读法）。

#### 就地更正（2026-11-26，T16 / 共享任务 `task-13` 复核）

本节原来写的是「① `67/67`」「`N` 串只有 67 条」「另外 **7** 个事件空体」。复核（口径**预注册**在
`fixtures/protocol_recount_plan.txt`，逐事件结果在 `fixtures/protocol_field_recount.tsv`）后：

| 旧说法 | 实测（可复现） | 差在哪 | 档位 |
|---|---|---|---|
| ① `67/67` | **64/64 有字段事件**；另 3 条 N 串属于**非事件**负载结构体（§3.4 的 `GameInfo` 9 / `GraphwarColor` 3 / `EventInfo` 2） | 把"67 条 N 串"当成了"67 个事件"；事件分母是 74 | 逐位 |
| 「`N` 串只有 **67** 条」 | **对**：67 = 64 事件结构体 + 3 负载结构体 | 数字对，构成没写清 | 逐位 |
| 「另外 **7** 个事件空体」 | **10 个**（与 §3.3 表自报的空体数一致） | 少 3 个：`GameHeartbeat`/`FunctionsCalculated`/`ClearBansRequest` 也是空体 | 逐位 |
| ② `67/67 全部字段` | 本轮**未复测**（只重跑上一轮工具的同一项自检：`反序列化侧未比出的键 = 0 条`） | — | — |
| ③ 48 种事件 + 1 条 LAN 广播 | 本轮**未复测** | — | — |

**0 字段结构体为什么没有 N 串**：`.rodata` 里 **77** 个结构体（74 个事件 +
`GameInfo`/`GraphwarColor`/`EventInfo`）**各有一条**短形式 `expecting` 文案 `struct <Name>`
（每条只被一处瘦函数引用：`lea rsi,[rip+…]` + `mov edx,<len>` + `jmp <GOT 槽>`）；
其中**恰好 67 个**（= 全部有字段的）**另有**一条 `struct <Name> with N elements`。
⇒ **"有字段"与"有 N 串"在 77 个结构体上 100% 同现**，10 个 0 字段事件只拿到短形式
—— 所以"没 N 串"是**形式不同**，不是缺数据。
机制是**推断**（未展开宏证实）：serde_derive **1.0.204**（二进制里带 `serde-1.0.204` /
`serde_json-1.0.121` 字面量）把 `with N elements` 后缀只在
`deserialize_seq` / `deserialize_seq_in_place` 里拼，0 字段结构体的 seq 分支不产出它。
**缺的证据**：没有把 0 字段结构体的宏展开拿出来对。

**改了哪些字**：① 的 `67/67` → `64/64 有字段事件`（+3 个负载结构体的说明）；"7 个"→"10 个"；
补上"`Serialize` 侧的 N 被 DCE、必须去 `Deserialize` 侧取"与"N 串三种扫法的坑（0 / 57 / 67）"。
**§3.3 全表一个字没动**（74 行逐行与实测对过，全部一致）。

复跑（三条，缺一条都不算复现）：

```bash
cd /home/CG/Myprojects/graphwar2-rebuild     # 或任一 checkout（.reference/ 要在本机）
PY=$PWD/.reference/venv/bin/python
$PY tools/protocol_recount.py --check-shape            # Serialize 侧 serialize_struct 立即数：0 命中（=被 DCE，不是扫描失败）
$PY tools/protocol_recount.py                          # 74 行 × A/B/WIRE_SPEC/§3.3 逐列比 + 统计
$PY tools/protocol_recount.py --controls               # 6 条正对照逐条打印（锚点/地址/独立传输/空体/77→67+10）
$PY tools/protocol_recount.py --tsv fixtures/protocol_field_recount.tsv
$PY tools/wire_fields.py --verify                      # 上一轮的工具（已修成无 xrefs.pkl 也能跑）：N 自校验失败 0 条
```

### 3.3 全表（74 条，按判别值升序；查找请按名字）

`str\|null` = `Option<String>`，`i64\|null` = `Option<i64>`，`enum(str)` = 枚举但**线上是字符串**
（**完整**取值集合见 §5.2，已穷举，不再只是"已知取值"）。

判别值一列现在**没有 `—`**：`63 = GameHeartbeat`、`65 = VersionInfo` 由 §5.1 定死。

| `Tick` | `0` | `current_tick`: i64 | 逐位（无抓包） |
| `TickRequest` | `1` | （空体 `{}`） | 逐位 + 观测（2 行） |
| `TickReply` | `2` | `current_tick`: i64 | 逐位 + 观测（4 行） |
| `Subscribe` | `3` | `subscriber_id`: i64, `subscribed_event_type`: str | 逐位（无抓包） |
| `NewConnectionRequest` | `4` | `major_version`: str, `minor_version`: str | 逐位 + 观测（2 行） |
| `NewConnection` | `5` | `connection_id`: i64 | 逐位 + 观测（2 行） |
| `ConnectionRemoved` | `6` | `connection_id`: i64, `reason`: str\|null | 逐位（无抓包） |
| `ConnectedToServer` | `7` | `connection_id`: i64 | 逐位（无抓包） |
| `NewPlayerRequest` | `8` | `connection_id`: i64 | 逐位 + 观测（2 行） |
| `NewBotRequest` | `9` | `connection_id`: i64, `level`: i64 | 逐位 + 观测（2 行） |
| `BotAdded` | `10` | `connection_id`: i64, `player_id`: i64, `level`: i64 | 逐位 + 观测（2 行） |
| `ChangeTeamRequest` | `11` | `player_id`: i64 | 逐位（无抓包） |
| `RemovePlayerRequest` | `12` | `player_id`: i64 | 逐位（无抓包） |
| `PlayerInfo` | `13` | `player_id`: i64, `connection_id`: i64 | 逐位 + 观测（3 行） |
| `EntityRemoved` | `14` | `entity_id`: i64 | 逐位（无抓包）→ **逐位 + 观测**（T69 更正：T53 真帧 3 条、冻结语料 658 帧） |
| `SoldierInfo` | `15` | `soldier_id`: i64, `player_id`: i64 | 逐位 + 观测（4 行） |
| `AddSoldierRequest` | `16` | `player_id`: i64 | 逐位（无抓包） |
| `RemoveSoldierRequest` | `17` | `player_id`: i64 | 逐位（无抓包） |
| `AxisModeChangeRequest` | `18` | （空体 `{}`） | 逐位（无抓包） |
| `FunctionModeChangeRequest` | `19` | （空体 `{}`） | 逐位（无抓包） |
| `TurnModeChangeRequest` | `20` | （空体 `{}`） | 逐位 + 观测（1 行） |
| `TimeModeChangeRequest` | `21` | （空体 `{}`） | 逐位 + 观测（1 行） |
| `GameNameRequest` | `22` | `game_name`: str | 逐位 + 观测（2 行） |
| `TargetInfo` | `23` | `target_id`: i64 | 逐位（无抓包）→ **逐位 + 观测**（T69 更正：冻结语料 254 帧；T53 未抓到） |
| `TeamInfo` | `24` | `entity_id`: i64, `team`: enum(str) | 逐位 + 观测（4 行） |
| `RemoveTeam` | `25` | `entity_id`: i64 | 逐位（无抓包）→ **逐位 + 观测**（T69 更正：T53 真帧 3 条、冻结语料 443 帧） |
| `PosInfo` | `26` | `entity_id`: i64, `pos_x`: f64, `pos_y`: f64, `radius`: f64 | 逐位 + 观测（3 行） |
| `LifeInfo` | `27` | `entity_id`: i64, `alive`: bool | 逐位 + 观测（8 行） |
| `LifeQueuedDeath` | `28` | `entity_id`: i64, `tick`: i64 | 逐位 + 观测（2 行） |
| `GameNameInfo` | `29` | `game_name`: str | 逐位 + 观测（2 行） |
| `GameStateInfo` | `30` | `game_state`: enum(str) | 逐位 + 观测（8 行） |
| `GameStartRequest` | `31` | （空体 `{}`） | 逐位 + 观测（1 行） |
| `FunctionFireRequest` | `32` | `player_id`: i64 | 逐位 + 观测（1 行） |
| `FunctionFire` | `33` | `soldier_id`: i64 | 逐位 + 观测（1 行） |
| `FunctionUpdateRequest` | `34` | `player_id`: i64, `function`: str | 逐位 + 观测（2 行） |
| `FunctionInfo` | `35` | `owner_id`: i64, `function`: str, `corrected_function`: str\|null | 逐位 + 观测（3 行） |
| `FunctionActive` | `36` | `owner_id`: i64, `active_tick`: i64 | 逐位（无抓包）→ **逐位 + 观测**（T69 更正：T53 真帧 8 条、冻结语料 1290 帧） |
| `FunctionPoints` | `37` | `owner_id`: i64, `start_x`: f64, `start_y`: f64, `end_x`: f64 | 逐位（无抓包）→ **逐位 + 观测**（T69 更正：T53 真帧 8 条、冻结语料 1291 帧） |
| `FunctionsCalculated` | `38` | （空体 `{}`） | 逐位（无抓包）→ **逐位 + 观测**（T69 更正：T53 真帧 4 条） |
| `ClearObstacles` | `39` | （空体 `{}`） | 逐位 + 观测（1 行） |
| `AddObstacle` | `40` | `pos_x`: f64, `pos_y`: f64, `radius`: f64 | 逐位 + 观测（3 行） |
| `DestroyObstacle` | `41` | `pos_x`: f64, `pos_y`: f64, `radius`: f64 | 逐位 + 观测（1 行） |
| `QueueDestroyObstacle` | `42` | `pos_x`: f64, `pos_y`: f64, `radius`: f64, `tick`: i64 | 逐位（无抓包）→ **逐位 + 观测**（T69 更正：T53 真帧 4 条） |
| `TurnInfo` | `43` | `player_id`: i64, `soldier_id`: i64 | 逐位 + 观测（2 行） |
| `EffectInfo` | `44` | `effect_id`: i64, `pos_x`: f64, `pos_y`: f64, `effect_type`: enum(str), `start_tick`: i64 | 逐位 + 观测（5 行） |
| `AxisModeInfo` | `45` | `axis_mode`: enum(str) | 逐位 + 观测（2 行） |
| `FunctionModeInfo` | `46` | `function_mode`: enum(str) | 逐位 + 观测（2 行） |
| `TurnModeInfo` | `47` | `turn_mode`: enum(str) | 逐位 + 观测（3 行） |
| `TimeModeInfo` | `48` | `time_mode`: enum(str) | 逐位 + 观测（4 行） |
| `EndOfTurnInfo` | `49` | `end_of_turn_tick`: i64, `time_mode`: enum(str) | 逐位 + 观测（1 行） |
| `SkinGraphicsRequest` | `50` | `entity_id`: i64, `graphics_str`: str | 逐位 + 观测（3 行） |
| `SkinGraphicsInfo` | `51` | `entity_id`: i64, `graphics_str`: str | 逐位 + 观测（4 行） |
| `FaceGraphicsRequest` | `52` | `entity_id`: i64, `graphics_str`: str | 逐位 + 观测（3 行） |
| `FaceGraphicsInfo` | `53` | `entity_id`: i64, `graphics_str`: str | 逐位 + 观测（4 行） |
| `HatGraphicsRequest` | `54` | `entity_id`: i64, `graphics_str`: str | 逐位 + 观测（3 行） |
| `HatGraphicsInfo` | `55` | `entity_id`: i64, `graphics_str`: str | 逐位 + 观测（4 行） |
| `EntityEffectInfo` | `56` | `entity_id`: i64, `effect_type`: enum(str) | 逐位 + 观测（4 行） |
| `TurnLimitInfo` | `57` | `turn_limit`: i64\|null | 逐位（无抓包）→ **逐位 + 观测**（T69 更正，见 §3.3.1） |
| `TurnCountInfo` | `58` | `turn_count`: i64 | 逐位 + 观测（1 行） |
| `NameRequest` | `59` | `entity_id`: i64, `name`: str | 逐位 + 观测（3 行） |
| `NameInfo` | `60` | `entity_id`: i64, `name`: str | 逐位 + 观测（3 行） |
| `ColorInfo` | `61` | `entity_id`: i64, `color`: `{r,g,b}` | 逐位 + 观测（3 行） |
| `GameInfo` | `62` | `game_info`: `GameInfo` | 逐位 + 观测（3 行） |
| `GameHeartbeat` | `63` | （空体 `{}`） | 逐位 + 逐位（arm64 跳转表，§5.1） |
| `GameRemoved` | `64` | `game_address`: str（地址） | 逐位（无抓包）→ **逐位 + 观测**（T69 更正，见 §3.3.1） |
| `VersionInfo` | `65` | `version`: str, `system`: str | 逐位 + 观测（1 行）+ 逐位（arm64 跳转表，§5.1） |
| `RankRequest` | `66` | `entity_id`: i64, `rank`: i64\|null | 逐位 + 观测（3 行） |
| `RankInfo` | `67` | `entity_id`: i64, `rank`: i64\|null | 逐位 + 观测（3 行） |
| `LockRequest` | `68` | `lock`: bool | 逐位（无抓包）→ **逐位 + 观测**（T69 更正，见 §3.3.1） |
| `LockInfo` | `69` | `lock`: bool | 逐位（无抓包）→ **逐位 + 观测**（T69 更正，见 §3.3.1） |
| `ChatMessageRequest` | `70` | `entity_id`: i64, `message`: str | 逐位（无抓包）→ **逐位 + 观测**（T69 更正，见 §3.3.1） |
| `ChatMessage` | `71` | `entity_id`: i64, `message`: str | 逐位（无抓包）→ **逐位 + 观测**（T69 更正，见 §3.3.1） |
| `BanConnectionRequest` | `72` | `player_connection_id`: i64, `leader_connection_id`: i64 | 逐位（无抓包） |
| `ClearBansRequest` | `73` | （空体 `{}`） | 逐位（无抓包） |

#### 3.3.1 T69 更正：6 行的「逐位（无抓包）」与 §7.8 自相矛盾

**改了什么**：上表 6 行的档位列原来是 `逐位（无抓包）`（原句保留在上表里，未删），
现改为 `逐位 + 观测`。**结论本身没变**（字段名/顺序/类型一处未改），变的是"有没有真实报文"这一判据。

| # | 事件 | 真帧来源 | 帧数 |
|---|---|---|---:|
| 1 | `LockInfo` (69) | T53 官服抓包（server→client） | 2 |
| 2 | `LockRequest` (68) | T53 官服抓包（client→server） | 2 |
| 3 | `ChatMessage` (71) | T53 官服抓包（server→client） | 1 |
| 4 | `ChatMessageRequest` (70) | T53 官服抓包（client→server） | 1 |
| 5 | `GameRemoved` (64) | T53 官服抓包（broker→client） | 1 |
| 6 | `TurnLimitInfo` (57) | **冻结语料 403 个文件 / 401 份回放**（非本轮抓包） | 21 |

**依据（T69 复算，2026-11-27）**：

* 真帧在 [`fixtures/protocol_live_frames.jsonl`](../fixtures/protocol_live_frames.jsonl)（1 717 条，T53 产出）；
  本文件 **§7.8** 的逐事件表早就写着这 6 类有真帧 ⇒ 原来的档位列是**同一文件内自相矛盾**。
  复算（逐事件计数）：
  ```bash
  python3 -c "import json,collections;c=collections.Counter(json.loads(l)['event'] for l in open('fixtures/protocol_live_frames.jsonl') if l.strip().startswith('{\"dir\"'));print({k:c[k] for k in ['LockInfo','LockRequest','ChatMessage','ChatMessageRequest','GameRemoved']})"
  # {'LockInfo': 2, 'LockRequest': 2, 'ChatMessage': 1, 'ChatMessageRequest': 1, 'GameRemoved': 1}
  ```
* `TurnLimitInfo` 的 21 帧在冻结回放里（T46 当年在 **gzip 压缩字节**上 grep ⇒ 假阴性，见 §6.2 的更正注）：
  ```bash
  python3 - <<'PY'
  import glob,gzip,json
  n=0
  for p in glob.glob('.reference/replays/gw2-replays-snapshot/replays/*'):
      try: lines=gzip.open(p,'rt',encoding='utf-8',errors='replace').read().splitlines()
      except Exception: continue
      for ln in lines:
          if 'TurnLimitInfo' in ln: n+=1
  print(n)   # 21
  PY
  ```
* **T69 顺带发现：还有 7 行同类虚报**（T65 抽样没抓到；本轮按事件名逐个查了 §3.3 全部 25 行「无抓包」，
  拿冻结语料 401 份回放 + T53 真帧逐名对表）。除上面 6 行外，**还有 7 行其实有真实流量**，已一并改档：
  `EntityRemoved`(14) / `TargetInfo`(23) / `RemoveTeam`(25) / `FunctionActive`(36) / `FunctionPoints`(37) /
  `FunctionsCalculated`(38) / `QueueDestroyObstacle`(42)。
* **确实还没有任何真实报文的只剩 12 行**（别为了整齐把整列都改掉）：
  `Tick`(0) / `Subscribe`(3) / `ConnectionRemoved`(6) / `ConnectedToServer`(7) / `ChangeTeamRequest`(11) /
  `RemovePlayerRequest`(12) / `AddSoldierRequest`(16) / `RemoveSoldierRequest`(17) /
  `AxisModeChangeRequest`(18) / `FunctionModeChangeRequest`(19) / `BanConnectionRequest`(72) / `ClearBansRequest`(73)
  —— 这些**既不在冻结回放里、T53 三会话 1 717 帧也没抓到**，「无抓包」成立。
  复算：
  ```bash
  python3 - <<'PY'
  import glob,gzip,json,collections
  # ① 冻结语料里的事件名计数
  c=collections.Counter()
  for p in glob.glob('.reference/replays/gw2-replays-snapshot/replays/*'):
      try: lines=gzip.open(p,'rt',encoding='utf-8',errors='replace').read().splitlines()
      except Exception: continue
      for ln in lines:
          try: e=json.loads(ln).get('event') or {}
          except Exception: continue
          c.update(e.keys())
  # ② T53 真帧里的事件名计数
  live=collections.Counter(json.loads(l)['event'] for l in open('fixtures/protocol_live_frames.jsonl')
                           if l.startswith('{"dir"'))
  names=['Tick','Subscribe','ConnectionRemoved','ConnectedToServer','ChangeTeamRequest','RemovePlayerRequest',
         'EntityRemoved','AddSoldierRequest','RemoveSoldierRequest','AxisModeChangeRequest','FunctionModeChangeRequest',
         'TargetInfo','RemoveTeam','FunctionActive','FunctionPoints','FunctionsCalculated','QueueDestroyObstacle',
         'BanConnectionRequest','ClearBansRequest']
  for n in names: print(n, c.get(n,0), live.get(n,0))
  PY
  ```

**同日另一条更正（`EventInfo`，§3.4 表）**：那个表的 `EventInfo` 行原来写的是 `tick`, `event`（顺序反了），
已就地改成 `event`, `tick` 并加了更正注（依据 `fixtures/struct_audit2.tsv` 的 E1/E3 两列）。

### 3.4 三个负载结构体（嵌在上面的字段里）

| 结构体 | 字段（按线序） | 出现在 | 档位 |
|---|---|---|---|
| `GameInfo` | `room_name`, `game_state`, `current_player_count`, `address`, `axis_mode`, `function_mode`, `turn_mode`, `time_mode`, `locked` | `GameInfo.game_info`；**以及 LAN 广播的裸对象** | 逐位 + 观测（3 行） |
| `GraphwarColor` | `r`, `g`, `b` | `ColorInfo.color` | 逐位 + 观测（3 行） |
| `EventInfo` | `event`, `tick`（**T69 更正**：原写 `tick`, `event`，顺序反了，见下） | 未观测到上线（内部排序用） | 逐位（E1 槽 + E3 内存布局，见下） |

> **T69 更正（2026-11-27）· `EventInfo` 的字段顺序是 `event` → `tick`，不是 `tick` → `event`。**
>
> 原表述保留在上面（`tick`, `event`），但它与同仓库 `16-client.md` §29.5 的
> `{"event":<GraphwarEvent>,"tick":N}` 以及 T56 的结构审计**互相矛盾** ⇒ 错的是本节。
>
> **依据（三条，均可复跑）**：
> 1. `fixtures/struct_audit2.tsv` 的 `EventInfo` 行：E1 `serialize_struct` 槽 `0x950560` 的
>    **N=2**，字段名取自 `Deserialize` visitor 的 `missing_field` 路径（`event` 串在 `0x1bc845`、
>    `tick` 在 `0x1b925c`），**顺序 = `missing_field` 调用序**：`event`@`0x397592` 先于 `tick`@`0x397843`；
>    E3 内存布局：`event`@`+0x00`（`GraphwarEvent` 占 `0x48`）、`tick`@`+0x48`（u32，
>    `0x3d62ac mov ecx,dword ptr [rax+rsi+0x48]`，在 `save_game` `0x3d5740` 内）、元素步长 `0x50`。
> 2. `src/graphwar_game_recorder.rs:188` 的 `EventInfo` 本轮已改成 `{ event: GraphwarEvent, tick: u32 }`
>    （T56 改的），录像读写两侧都按这个顺序。
> 3. 反汇编自证：`python3 tools/addr_probe.py dis 0x397592`（visitor 分支）与
>    `python3 tools/addr_probe.py dis 0x3d62ac`（`tick` 读 `+0x48`）。
>
> **为什么重要**：`EventInfo` 是录像格式的唯一结构体（`save_game` 手写拼接、`replay_player` 解析），
> 顺序反了会让照文档写录像读写的人把 `event`/`tick` 两个键换个位置。


LAN 广播（UDP 发现，§1）的负载**就是** `GameInfo` 这 9 个字段，**没有外层键**：

```json
{"room_name":"Graphwar Game","game_state":"Setup","current_player_count":1,
 "address":"[::1]:43717","axis_mode":"EveryUnit","function_mode":"NormalFunction",
 "turn_mode":"SequentialTurns","time_mode":"Timer1m","locked":false}
```

⚠️ **两个曾经写错的字段名，本轮就地更正**：

| 位置 | 旧文档 | 实测 | 证据 |
|---|---|---|---|
| `LockInfo` / `LockRequest` 的字段 | `locked`（候选） | **`lock`** | 字面量在 `0x1ba58c`（4 字节），`Serialize` 在 `0x50ca30` / `0x50e420` |
| `GraphwarColor` 的字段 | `rgb`（候选） | **`r` / `g` / `b`** | `Serialize` 在 `0x464c00`，三次 1 字节 `serialize_field`（`0x1c18f5/6/7`） |

`rgb` 这个"字段"是**假象**：那三个 1 字节字面量 `r`/`g`/`b` 在 `.rodata` 里紧挨着，
`strings` 把它读成了一条 `rgb`。`locked` 则是 `GameInfo` 的字段名（那个确实叫 `locked`），
被错套到了 `LockInfo` 上 —— **两个结构体的字段名不同，别互相套用**。

### 3.5 验收：旧"serde 按声明顺序序列化"那条推断，**已升级成观测**

早先的 13 个强类型事件只有一条弱证据：41 行抓包里键序相同，
而"serde 按字段声明顺序序列化"本身是**推断**。本轮用二进制把这条推断验掉了：

| 问题 | 结果 | 档位 |
|---|---|---|
| 抓包键序 == 二进制 `serialize_field` 顺序？ | **一致（13/13 个强类型事件，40 行）** | 逐位 + 观测 |
| 其余抓到的事件呢？ | **一致（48 种单键事件 + 1 条裸 LAN 广播，共 133 行）** | 逐位 + 观测 |
| 出现 `rename` / `skip_serializing_if` 了吗？ | **没有**：**64 个有字段事件**（74 个事件里的 10 个空体事件，`serialize_field` 次数本来就是 0）的 `serialize_field` 次数与 `deserialize_struct` 的 `fields.len` 立即数 **逐个相等**（`struct … with N elements` 的 N 作为旁证也逐个相等）；键名与 Rust 字段名同名（无改名痕迹） | 逐位 |

> 2026-11-26（T16）就地更正：这一行原写「**67 个事件**的 `serialize_field` 次数与
> `struct … with N elements` 的 N 逐个相等」。实测：事件分母是 **74**，其中 10 个空体事件的
> 次数是 0（它们**没有** N 串，见 §3.2）；逐个相等的是 **64 个有字段事件**。
> 另 **3** 条 N 串属于非事件的负载结构体（`GameInfo`/`GraphwarColor`/`EventInfo`），
> 校验时**不能**与事件混着数。

⇒ **"serde 按声明顺序序列化"在本二进制上成立**，而且线上键序现在有**两个互相独立**的
证据源（产出报文的代码 / 真实抓包）。若哪天两者不一致，会先炸
`tests/wire_format.rs::capture_key_order_matches_binary`。

复现：

```bash
# ① 上一轮的工具（2026-11-26 修过：xrefs.pkl 缺失时现场重建索引，本机可直接跑）
../.reference/venv/bin/python tools/wire_fields.py --verify     # 表 + 三道自校验（N 自校验失败 0 条）
# ② 本轮逐事件重数（两个独立方向 + N 串三口径），74 行
../.reference/venv/bin/python tools/protocol_recount.py
../.reference/venv/bin/python tools/protocol_recount.py --tsv fixtures/protocol_field_recount.tsv
cargo test --offline --test wire_format                              # 与抓包/与表对账
```

## 4. UI 文本（旁证玩法流程）

`Team 1 Victory!` / `Team 2 Victory!` / `YOU WON` / `YOU DID NOT WIN` —— 胜负是**按队伍**结算的，
与 §3.2 的队伍事件一致。

## 5. 判别值与枚举取值（缺口 A / B，**本轮已闭合**）

之前这里挂着两条"未知"：`VersionInfo` / `GameHeartbeat` 的判别值（§5.1），
以及各线上字符串枚举的**完整**取值集合（§5.2）。两条现在都**穷举**掉了，
下面是做法与判据；真正剩下的未知在 §5.3。

复现（两个脚本都是 stdlib only，`--verify` 不自洽退出码 1）：

```bash
../.venv/bin/python tools/wire_enums.py        --verify   # 缺口 B（x86 目标版）
../.venv/bin/python tools/event_tags_arm64.py  --verify   # 缺口 A（arm64 未 strip 版）
```

两个脚本都会把**被分析文件的 sha256** 打出来，结论绑定到具体字节：

| 工件 | sha256 | 来源 |
|---|---|---|
| `libgraphwarrust.so`（x86-64，stripped） | `9a538115…cabed187` | `.reference/steam/2026-08-28/`（= Steam 2026-08-28 版，`MANIFEST.tsv` 第 4 行） |
| `libgraphwarrust.so`（arm64，**未 strip**） | `8a612e95…` | `Graphwar II_1.0.apks` → `split_config.arm64_v8a.apk` |

下文所有 `0x…` 都是 **ELF 虚地址**（= REA/Ghidra 地址 − `0x100000`），
x86 与 arm64 各自一套、不要混用。

### 5.1 缺口 A：`63 = GameHeartbeat`、`65 = VersionInfo`

**先说结论的唯一性判据**：`enum GraphwarEvent` 的**声明顺序**就是判别值，
而 serde 的 `VARIANTS: &[&str; 74]` 是**按声明顺序**排的全部变体名 —— 所以
「`VARIANTS[63]` 是谁」这个问句本身就有唯一答案。难点只是**找到那张表**。
两条**互相独立**的证据给出同一张表、同一个位置：

| # | 证据 | 内容 | 档 |
|---|---|---|---|
| ① | x86 目标版 `.data.rel.ro` **`0x961608`** 的 `VARIANTS` | 74 项；`[62]=GameInfo`，**`[63]=GameHeartbeat`**，`[64]=GameRemoved`，**`[65]=VersionInfo`**，`[66]=RankRequest`；且 `docs/07` §7 那 **72 条解出的判别值逐个落在同名格上（72/72）** | 逐位 |
| ② | arm64 未 strip 版 `GraphwarEvent::serialize`（`0x4695ac`）的**判别值跳转表** | 表在 `0x19e770`（u16，单位 4 B，臂区基址 `0x4695e4`）；`[63]` 臂 `0x4698e4` → 写长度 **13** 的 `"GameHeartbeat"`（`.rodata 0x19f207`），`[65]` 臂 `0x4699bc` → 写长度 **11** 的 `"VersionInfo"`（`0x19f21f`）；整表 **74 格**，`[74]` 起填充为 0（绕回第 0 臂） | 逐位 |

为什么 ① 里的"位置 = 判别值"不是假设？三条一起看：

* serde derive 对枚举生成的 `deserialize_enum(NAME, VARIANTS, V)` **就是**按声明顺序拿
  `VARIANTS` 建 `__Field::__field0..__fieldN`，而 `serialize_*_variant(NAME, N, ...)`
  的 `N` 用的是同一个下标 —— 两者由同一个 `syn` 遍历产出，**不存在只改一个的可能**；
* ① 上 72 条**已知**判别值（本来是走完全不同的路径 `0x3d38f0` 的名字分派表解出来的）
  在这张表里**逐个同格**，包括那些"看起来会错"的（`PlayerInfo`=13、`FunctionPoints`=37、
  `ColorInfo`=61）—— 若是巧合，72 条同时巧合的概率是 0；
* ② 的下标**不是**"表里的位置"，而是运行期从 `Event` 的 tag word 算出来的**真判别值**
  （`eor x11,x10,#0x8000000000000000` 把 `tag` 还原成 `N`），因此 ② 与 ① 的机制完全不同。

⇒ 缺口 A 不是"两个候选之一"，是**定死的**：`GameHeartbeat = 63`、`VersionInfo = 65`。
`src/events.rs` 里"候选对应是推断"那句话可以删了（本轮未改该文件，见 §5.4）。

**顺带更正一处旧结论**：`enum Event` 不是"**≥ 75** 个变体"，是**恰好 74 个**（`0..=73`）——
① 的 `N` 是 `mov ecx, 0x4a`（=74）这个立即数，② 的跳转表只有 74 格、第 75 格起是填充。
所以 `0x3d3660` 那个 `0x800000000000004a`（=74）**不在** `GraphwarEvent` 的判别值空间里，
它的语义仍是未知（`docs/112` §10.2 判为 `HashMap` key，本轮未复核）。

#### 5.1.1 为什么旧路子找不到它们（留档）

旧文档说"全 `.text` 里找不到 materialise 它们常量的地方"，指的是
`0x8000000000000000 | N` 在**构造点**的三种编码形态（`or` / `add` / `lea`）。
缺号的两条**恰好没有构造点**：`GameHeartbeat` 只在"心跳"里被发，`VersionInfo` 也只在
建连握手时发 —— 都在别的 crate 路径上，本库里只有**序列化实现**与**名字**。
所以"扫不到常量"是对的，但**结论**（"所以不知道"）是错的：判别值不必从构造点拿，
`Serialize` 的跳转表下标本身就是它。

### 5.2 缺口 B：7 个线上枚举的**完整**取值集合

| 枚举 | 线上字段 | 个数 | 判别值 → 名字（= 声明顺序） |
|---|---|---|---|
| `AxisMode` | `axis_mode` | 4 | 0 `NoAxis` · 1 `OnlyMain` · 2 `EveryFive` · 3 `EveryUnit` |
| `FunctionMode` | `function_mode` | 2 | 0 `NormalFunction` · 1 `DiffEqFunction` |
| `TurnMode` | `turn_mode` | 2 | 0 `SequentialTurns` · 1 `SimultaneousTurns` |
| `TimeMode` | `time_mode` | 6 | 0 `Timer30s` · 1 `Timer1m` · 2 `Timer2m` · 3 `Timer3m` · 4 `Timer5m` · 5 `TimerInf` |
| `GraphwarGameState` | `game_state` | 8 | 0 `Connecting` · 1 `Setup` · 2 `WaitingForFunctions` · 3 `CalculatingResults` · 4 `SynchronizingResults` · 5 `ExecutingResults` · 6 `EndingGame` · 7 `Disconnected` |
| `GraphwarTeam` | `team` | 2 | 0 `Team1` · 1 `Team2` |
| `EffectType` | `effect_type` | 4 | 0 `ExplosionEffect` · 1 `DeathEffect` · 2 `SparkEffect` · 3 `AshEffect` |

#### 5.2.1 穷尽性判据（这是"为什么就这些"的全部理由）

`#[derive(Deserialize)]` 对枚举会生成 `deserialize_enum("AxisMode", VARIANTS, V)`，
其中 `VARIANTS: &'static [&'static str]` 是**全部**变体名、**按声明顺序**。
认不出来时走 `Error::unknown_variant(值, VARIANTS)`，那条错误路径把 `VARIANTS`
**地址与长度都写成了立即数**：

```text
lea  r8, [rip + VARIANTS]     ; 4c 8d 05 <disp32>   （或 lea rdx, …）
mov  ecx, N                   ; b9 <imm32>          N = 变体个数
call <unknown_variant>
```

所以判据是**结构性的、可穷举的**，不是"抓到过这几个"：

1. **闭集**：全 `.text` 扫这个指令形状，命中**恰好 8 张表** —— `GraphwarEvent` 一张，
   加上表里这 7 个值枚举各一张。**没有第 9 张**，所以本二进制里没有别的 serde 枚举。
   这个形状是 `serde` + `serde_json` 对枚举的**固定**代码生成，漏一个就说明漏了一个 enum。
   （旁证：若按「`.data.rel.ro` 里连续 (指针,长度) 对」去扫，能扫出 64 段 `&[&str]`，
   其中 62 段落在 `chrono` / `regex` / `reqwest` / `neli` 的依赖代码里，
   全都**不在**上面这个指令形状上 —— 它们不是 serde 枚举。）
2. **个数由代码给**：每张表的 `N` 是 `mov ecx, N` 的立即数，不是数出来的。
3. **内容由重定位给**：表元素是 `(&'static str, len)`，指针在 `.rela.dyn` 的
   `R_X86_64_RELATIVE` 里（**文件里是 0**，直接读文件读出来是空 —— 这也是旧文档
   在 `.rodata` 里找不全的原因之一）。`len` 是精确长度，不靠 NUL 终止。
4. **顺序 = 判别值**：`VARIANTS` 是声明顺序，`__Field::__fieldN` 与
   `serialize_*_variant(_, N, _)` 用同一个 N。

#### 5.2.2 校准点：`GameState` 必须能复现

方法有效性的硬判据：`GraphwarGameState` 的真值此前已由三条独立线索记为
`.data.rel.ro 0x9586d0` 的 `[&str; 8]`，**字节长 10/5/19/18/20/16/10/12**
（`docs/14` §11、`src/turnstate.rs`）。本方法解出来**一字不差**：

```
0x9586d0 N=8  Connecting(10) Setup(5) WaitingForFunctions(19) CalculatingResults(18)
              SynchronizingResults(20) ExecutingResults(16) EndingGame(10) Disconnected(12)
```

⇒ 长度、顺序、地址三项全中，方法可信。`tools/wire_enums.py --verify` 把它写成硬断言。

⚠️ 这 7 组取值本轮**只落在文档与本工具里**，没有写进 `src/`：见 §5.4。

#### 5.2.3 与 arm64 版交叉（判别值顺序的独立复核）

x86 版是 stripped，拿不到符号；arm64 版有符号，可以直接读 `Serialize` 的实现，
**它的顺序不经过 `VARIANTS`**（是 `ldrb` 拿判别值 + `adrp/add` 拿名字字面量）：

| 枚举 | arm64 证据 | 决定性指令 |
|---|---|---|
| `GraphwarGameState` | `0x4a52f4` | `ldrb w8,[x0]` 后 8 路分派，各臂 `(ptr,len)` 长度 10/5/19/18/20/16/10/12 |
| `AxisMode` | `0x4b07b4`（`visit_str`） | 6/8/9 字节比较，回填 `__field` 下标 0..3 |
| `TimeMode` | `0x4b08cc`（`visit_str`） | 同上，下标 0..5（`Timer1m/2m/3m/5m` 用 `add w13,w10,#0x10/0x20/0x40,lsl #12` 折叠成同一模板） |
| `EffectType` | `0x415f00`（`visit_str`） | 同上，下标 0..3 |
| `FunctionMode` | `0x470014` | `tst w21,#1` + `csel x2, DiffEqFunction, NormalFunction, ne` |
| `TurnMode` | `0x479310` | `tbz w21,#0` → `SequentialTurns`，否则 `SimultaneousTurns` |
| `GraphwarTeam` | `0x478574` | `cmp w10,#0` + `csel x2, Team2, Team1, ne` |

7 个枚举**逐个与 x86 的 `VARIANTS` 顺序一致**（`tools/wire_enums.py --verify` 校验集合，
`tools/event_tags_arm64.py` 用同一套符号锚定手法校验 `GraphwarEvent`）。
反过来，`GraphwarEvent` 的 74 条在 arm64 上是 **72/72 与 x86 名字分派表同值**（§5.1），
两套证据互为对方的校准点。

#### 5.2.4 顺带说明 `Subscribe.subscribed_event_type`

这个字段是 **`str`，不是枚举**（`Serialize` 侧走 `String` 单态 `0x3cb250`），
所以它**没有** `VARIANTS` 表 —— 它收的是 §7 那套 **snake_case 事件名**
（`tick_event` / `name_info_event` …，正是 `0x3d38f0` 比较的那 72 条）。
取值集合 = §7.2 全表左列；这一条是**推断**（有分派代码与字段同源，但没有抓到过
带该字段的真实报文），缺的证据是**一条 `Subscribe` 报文**。

### 5.3 仍然未知（本轮之后剩下的）

- **语义**：字段名与顺序是定死的，但"这个值是什么意思"仍有没定的：
  `address` / `game_address` 的具体地址格式（线上观测为字符串，如 `"[::1]:43717"` /
  `"69.164.213.144:35981"`）。
- **`EventInfo{tick,event}` 是否上线**：结构体读出来了（§3.4），但没观测到它作为
  报文键出现，也没有抓包 —— 用途**未知**。
- **权威端在哪里**：`graphwar_game_server.rs` 看起来是房间内权威端，但"谁判定命中/死亡"
  尚未证实。
- **`0x800000000000004a`（=74）是什么 key**：见 §5.1 末尾，它是某个 `HashMap` 的 key，
  但**不是** `GraphwarEvent` 的判别值。

### 5.4 `src/` 侧为什么一处没改（交下一轮，一次改完）

本轮的结论**全部落在文档与工具里**，`src/` 一个字节都没动。这**不是漏做**，是两处硬约束：

1. **`src/events.rs` 不在本轮允许改的范围内。** 它的模块文档还写着
   "63/65 的候选是 `GameHeartbeat` / `VersionInfo`，**属推断**" 和
   "`enum Event` **至少有 75 个变体**"——按 §5.1 这两句都该改成
   **74 个变体、63 = `GameHeartbeat`、65 = `VersionInfo`，逐位**。
2. **改 `src/` 任何文件都会让 `docs/coverage-matrix.tsv` 的 `src_tree_sha256` 变**，
   于是 `tools/coverage_matrix.py --check` 要求**同一个提交里**重跑生成器、
   一起提交 `docs/coverage-matrix.tsv` 与 `docs/149-coverage-matrix.md`。
   （本轮试过只加一条纯注释：`--check` 立刻失败，差异就是那一行 `src_tree_sha256`。）

⇒ 下一轮把这几件事**当一个原子提交**做完：

| 要改的 | 改成什么 |
|---|---|
| `src/events.rs` | 枚举补 `GameHeartbeat = 63`、`VersionInfo = 65` 两个变体；模块文档改成"74 个变体、逐位" |
| `tests/events.rs` | 「名字 → 判别值」全表加这两条 |
| `src/_scaffold/protocol.rs` | `WIRE_SPEC` 里这两条的 `tag: None` → `Some(63)` / `Some(65)`（`docs/07` §3.3 已按此写）；再加一张 `WIRE_VALUE_ENUMS` 常量表承载 §5.2 那 7 组 |
| `tests/wire_format.rs` | `tag_column_agrees_with_events_rs` 的"只有 2 个没有判别值"断言随之失效，改成 0 个 |
| `docs/coverage-matrix.tsv`、`docs/149-coverage-matrix.md` | 重跑 `python3 tools/coverage_matrix.py` 生成 |

**判据不变**：改了以后 `cargo test` 必须仍全绿；这两个判别值是**逐位**，不是推断。


---

## 6. 事件覆盖：74/74 已实现（原 `96-protocol-coverage`）

> 全文：[`archive/96-protocol-coverage.md`](archive/96-protocol-coverage.md)。


### 6.1 结论

| | 数量 |
|---|---|
| 二进制里的事件名（按 `Serialize` 实现全量提取） | **74** |
| `src/_scaffold/protocol.rs` 已实现（`WIRE_SPEC` 74 条 + `emit_*`） | **74** |
| **缺** | **0** |

**73 → 74 的原因（本轮更正）**：上一版的 73 = `src/events.rs` 里 **72 个有判别值的**变体
+ `GameHeartbeat`。它漏掉了 **`VersionInfo`** —— 那个事件有 `Serialize` 实现
（`0x50d3a0`）、有线上名字、也有抓包（夹具 1 行），只是**判别值未知**所以不在
`events.rs` 里。按"二进制里有几个 `Serialize` 实现"数，是 **74**。

数字沿革：44 → 50/23 → 73/73/0 → **74/74/0**。旧版"缺 24"里有 5 个其实早就实现了，
只是当时没按词边界查。

### 6.2 原缺的 23 个：现在怎么实现的

"N（serde 原文）"来自 `.rodata` 的 `<Name>Event with N elements`，**观测**、可信。
"实现"一列是本轮代码形状（`src/_scaffold/protocol.rs` 末节；测试 `_scaffold::protocol::supplemented_event_tests`）。

| 事件 | N（serde 原文） | 实现 | 证据档 |
|---|---|---|---|
| `NameInfo` | 2 | 强类型 `entity_id,name` | **逐位**（夹具 3 行） |
| `NameRequest` | 2 | 强类型 `entity_id,name` | **逐位**（夹具 3 行） |
| `RankInfo` | 2 | 强类型 `entity_id,rank`（`rank` 可为 `null`） | **逐位**（夹具 3 行） |
| `RankRequest` | 2 | 强类型 `entity_id,rank`（`rank` 可为 `null`） | **逐位**（夹具 3 行） |
| `SkinGraphicsInfo` | 2 | 强类型 `entity_id,graphics_str` | **逐位**（夹具 4 行） |
| `SkinGraphicsRequest` | 2 | 强类型 `entity_id,graphics_str` | **逐位**（夹具 3 行） |
| `FaceGraphicsInfo` | 2 | 强类型 `entity_id,graphics_str` | **逐位**（夹具 4 行） |
| `FaceGraphicsRequest` | 2 | 强类型 `entity_id,graphics_str` | **逐位**（夹具 3 行） |
| `HatGraphicsInfo` | 2 | 强类型 `entity_id,graphics_str` | **逐位**（夹具 4 行） |
| `HatGraphicsRequest` | 2 | 强类型 `entity_id,graphics_str` | **逐位**（夹具 3 行） |
| `EntityEffectInfo` | 2 | 强类型 `entity_id,effect_type` | **逐位**（夹具 4 行） |
| `VersionInfo` | 2 | 强类型 `version,system` | **逐位**（夹具 1 行） |
| `BotAdded` | 3 | 强类型 `connection_id,player_id,level` | **逐位**（夹具 2 行） |
| `ClearObstacles` | 无此串（空体） | 强类型（无字段，体恒 `{}`） | **逐位** + 观测（夹具 1 行，空体） |
| `LockInfo` | 1 | 强类型 `lock: bool` | **逐位** + **观测**（T53 真帧 2 条：`{"lock":true}`/`{"lock":false}`；`0x50ca30`） |
| `LockRequest` | 1 | 强类型 `lock: bool` | **逐位** + **观测**（T53 真帧 2 条，client→server；`0x50e420`） |
| `ChatMessage` | 2 | 强类型 `entity_id: i64, message: str` | **逐位** + **观测**（T53 真帧 1 条；`0x511320`） |
| `ChatMessageRequest` | 2 | 强类型 `entity_id: i64, message: str` | **逐位** + **观测**（T53 真帧 1 条，client→server；`0x5124e0`） |
| `GameRemoved` | 1 | 强类型 `game_address: str`（与 `GameInfo.address` 同类型） | **逐位** + **观测**（T53 真帧 1 条，broker 广播；`0x511de0`） |
| `TurnLimitInfo` | 1 | 强类型 `turn_limit: i64\|null`（与 `RankInfo.rank` 同类型） | **逐位** + **观测**（冻结语料 **21 份回放**各有 1 帧，值 `1/5/6/10`；`0x50f5d0`） |
| `BanConnectionRequest` | 2 | 强类型 `player_connection_id: i64, leader_connection_id: i64` | **逐位**（T53 仍未抓到；`0x513cd0`） |
| `GameHeartbeat` | 无此串（空体） | 强类型（无字段，体恒 `{}`） | **逐位**（T53 三会话 1717 帧仍 0 帧；`0x510a90` 一次 `serialize_field` 都没有） |
| `ClearBansRequest` | 无此串（空体） | 强类型（无字段，体恒 `{}`） | **逐位**（T53 仍未抓到；`0x5137c0` 同上） |

汇总：**23 个名字全部是强类型、能解析、能逐字节回放、也能从零构造**（`emit_*`）。
其中 **14 种（41 行）** 有冻结语料抓包；另有 **6 种**由 **T53 连官服抓包**补上真实流量
（`LockInfo`、`LockRequest`、`ChatMessage`、`ChatMessageRequest`、`GameRemoved`、`TurnLimitInfo`）——
真帧与逐项核对见 **§7.8**；**剩 3 种**（`BanConnectionRequest`、`GameHeartbeat`、`ClearBansRequest`）
到 T53 为止仍无任何真实流量，键名与键序只能靠二进制的 `serialize_field` 调用序定死
（**逐位**，语义仍是**推断**）。

> ⚠️ 旧版本这里写的是"其余 9 种从未抓到过真实流量"，其中 **`TurnLimitInfo` 是假阴性**：
> T46 当初是在**压缩回放字节**上搜字符串，而回放是 gzip 的 ⇒ 21 份回放里的真帧没被看见
> （T53 解压后 403/403 全扫，见 `docs/06` §110.5）。

#### 6.2.1 那 10 个原来为什么只做"透传"（**已作废，留档**）

透传 = 结构体**不声明任何字段**：解析时把整段 `{…}` 的键与原始值文本按顺序存下，
序列化时原样拼回。当时的理由是：词汇表能拿到，**逐事件归属拿不到** ——
§3 里那些"已知字段"是**相邻字符串**读出来的，不是从该事件的 `Serialize` 读出来的，
所以在拿到一次真实抓包之前，把它们写成结构体字段就是把推断当结论。

**这条理由本轮不成立了**，因为找到了比抓包更硬的证据：`serialize_field` 的**调用序**
就是产出报文的代码本体。10 个全部升级成强类型，并各自配了 `emit_*`。
`extra` 保留（原透传实现的唯一优点：对端多发字段也不丢）。

⚠️ 因此 `_scaffold::protocol::supplemented_event_tests` 里
`passthrough_events_declare_no_field_names` 这条断言**已被替换**为
`upgraded_events_declare_the_binary_field_names`（"字段名与键序必须逐字等于二进制读出值"），
另有 `passthrough_keeps_escaped_strings_verbatim` 的断言对象从"透传的 `extra`"
改为"强类型字段 + 未知字段的 `extra`"，意图不变。**这是本轮唯一改动的既有断言。**


### 6.3 两种名字别混：线上键是 CamelCase，内部分派键是 snake_case


`02-module-map.md` 发现 `0x3d38f0` 里被比较的键是 **`name_info_event` / `rank_info_event`** 这种
**snake_case + `_event`** 形态，而真实抓包/replay 里的 JSON 键是 **`NameInfo` / `RankInfo`**。

两套名字都真实存在，但**用途不同**：

| 名字形态 | 出现在哪 | 是不是线格式 |
|---|---|---|
| `NameInfo`（CamelCase） | 抓包、380 份 replay 的 JSON 键 | **是**——`src/_scaffold/protocol.rs` 用的就是这套，已逐行对拍 |
| `name_info_event`（snake_case） | `.rodata` 里被 `0x3d38f0` 比较的键；serde 的字段名表 | **不是**——内部结构体字段名/分派键 |

⇒ **补协议时写 CamelCase**。`02-module-map.md` 提到的那组 snake_case 名字是内部分派层的，
把它当成线上键会写出错误的线格式。


### 6.4 判别值已解全（72 条），`events.rs` 已改


> 本节原先写的是"别急着改，先分清 enum 判别值 vs handler 下标"。
> **现在已经分清了，结论是 enum 判别值，已经改了。** 下面是收口的记录。

`07-protocol.md` 把 `0x3d38f0` 那张表解全：**72 条**（覆盖 0..=73，缺 63/65），四道自校验全过
（字节区间铺满 `[0,len)` 72/72、`0x8000…|N` 写进 tag word 17/17、名字在 `.rodata` 找到 69/72、
`0x1bf537` 的排序数组严格递增 32/32）。

**"enum 判别值"的两条硬证据**：
1. 同一个 N 被当成 `0x8000000000000000|N` 写进 `Event` 的 `+0`；
2. 公共尾 `0x3d4c5c` 拿**裸 N** 当 `HashMap<u64,_>`(entry `0x38`) 的 key 走 hashbrown 查表
   ——**不存在**按 N 索引的函数指针数组（handler 下标该有的形状不存在）。

⇒ `src/events.rs` 已从 **33 → 72** 个变体，判别值换成实测值。旧的"顺序 = `.rodata`
变体名表位置"假设**已被就地证伪**（`PlayerInfo` 10→**13**、`FunctionPoints` 31→**37**，
差值 +1..+6 不是常数，那段串缺 5 个变体）。

**线格式仍然一字未动**（判别值不上线，见 §4）。

下面保留原记录，作为"当时为什么不敢改"的档案：

`02-module-map.md` 报告：`0x3d38f0` 的**长度跳表 + 两段 16 字节 SIMD 比较 + 常量折叠**
可以逐位解出「事件名 ↔ 数字」20+ 条（`name_info_event`=60、`rank_info_event`=67、
`entity_removed_event`=14、`player_info_event`=13 …），且 `K+16 == len` 全中可自校验。

这条线索**很有价值**，因为它可能终于能验证 `src/events.rs` 那 33 个悬空的判别值。
但**在改 `events.rs` 之前必须先分清一件事**：

> 那些数字是 **`enum Event` 的判别值**，还是**分派表的 handler 下标**？

两者都能解释"名字 ↔ 数字"，但只有前者能拿去改 `events.rs`。目前 `02-module-map.md` 只说
"构造处 + 反查表两处独立命中"，**没有直接证据**区分这两者。

另外注意量级：`0x3d38f0` 给出的数字已经到 **67**，而 `events.rs` 现在只有 **33 个变体**
⇒ 无论那些数字是什么，`events.rs` 的**枚举本身是不完整的**，这一点已可确认。


## 7. 事件名 ↔ 判别值全表（72 条，原 `114-event-tags`）

> 全文（含三道自校验的逐条字节证据）：[`archive/114-event-tags.md`](02-module-map.md)。

### 7.1 一页结论

| 问题 | 答案 | 等级 |
|---|---|---|
| 解出多少条 | **72 条**「snake_case 名字 → 数字」，覆盖 `0..=73` 除 `63`/`65` 外的全部整数值 | **逐位验证** |
| 自校验 ①（长度）| 每条相等测试的字节区间并集**恰好铺满** `[0, len)`，无空洞无冲突 → **72/72** | **逐位验证** |
| 自校验 ②（tag word）| 17 条分支会顺手拼 `Event` 前缀，`+0` 处的 `0x8000000000000000 \| N` 与 `%ebx` **完全相等** → **17/17** | **逐位验证** |
| 自校验 ③（`.rodata`）| 72 条里 **69 条**能在 `.rodata` 里逐字节找到；剩 3 条是 LLVM 用两条已有串的**重叠片段**拼出来的（§4.3） | **观测** |
| 自校验 ④（排序数组）| `.rodata` `0x1bf537` 那 32 条名字按本次解出的判别值**严格递增**（13,14,15,19,23,…60）→ **32/32**（§4.4） | **观测** |
| 那些数字是什么 | **`enum Event` 的判别值**（tag word 的低位）。**不是** handler 下标 | **逐位验证** |
| `src/events.rs` 旧编号 | **错**。不是"差一个常数"，`PlayerInfo` 10→**13**、`FunctionPoints` 31→**37** | **逐位验证** |
| `enum Event` 有多大 | **恰好 74 个变体**（判别值 `0..=73`，全部具名；见 §5.1） | **逐位**（§5.1 ① 的 `N = 0x4a` 立即数 + ② 的 74 格跳转表）。旧写的「≥75 个变体 / 具名 72 个」**已作废** |
| 线格式 | **完全没变**：线上仍是外部标签 JSON，判别值不上线（`07-protocol.md` §4，380 份 replay） | **观测**（沿用上游结论） |

改动落地：`src/events.rs`（枚举重写 = 72 变体 + 实测值 + 名字对照表）、
`tests/events.rs`（新增「名字 → 判别值」全表钉死）、本文、`tools/event_tags.py`（复现脚本）。
**`cargo test` 205 → 206 全绿**。

#### 7.1.1 生产点计数的新口径（2026-11-10，任务 83 + 91 —— **引用 tag 计数前先读这一段**）

判别值（tag word）在 x86 上是 `i64::MIN | n`，LLVM 有**五种** materialize 写法，
`tools/addr_probe.py tags` 现在五种都认（③′ 是任务 91 补的，见本节后半）：

| 形态 | 写法 | 判据 |
|---|---|---|
| ① | `movabs r, 0x7fffffffffffffff` + `add r, n+1` | 基址 `i64::MAX`，`tag = 0x8000…0 + imm − 1` |
| ② | `movabs r, 0x7fffffffffffffff` + `inc r` | 基址 `i64::MAX`，`inc` ⇒ tag 0 |
| ③ | `movabs r, 0x8000…\|n` 直写 | 立即数直接就是 tag |
| **③′** | `movabs r, 0x8000…\|n` + 再修饰一次（`add/or/inc/lea` 正立即数） | `tag = n + imm`（`or` 用按位或）；**另需该点在 `src/*.rs` 投票的函数里**（§7.1.1b） |
| ④ | `movabs r, 0x8000000000000000` + `add r, n`（同族 `or r, n` / `inc r` / `lea r, [r+n]`） | 基址是 **2^63 本身**，`n` **从 0 起算**；`n = 0`（无后修饰）就是 tag 0 |

> ⚠ **两种基址差 1，别混**（`dispatch/91` §6 就是这么混出来的）：形态① 的基址是
> `i64::MAX = 0x7fff_ffff_ffff_ffff` ⇒ `+imm` 得 `0x8000…|（imm−1）`，**tag = imm − 1**；
> 形态④ 的基址是 `2^63 = 0x8000_0000_0000_0000` ⇒ `+n` 直接得 tag，**tag = n**。
> 实例：`LocalPlayer` 的五处发布基址是 `isize::MAX`（`0x519f4e movabs rbp,0x7fffffffffffffff`），
> 所以 `0x51a443 add rbp,0x43 ⇒ 66`、`0x51a3e7 lea rax,[rbp+0x37] ⇒ 54` —— **都不减一也不加一**
> （裁决依据 = 指令 + 基址 + 结果三样一起看；按 2^63 复算会得出"差 1"的假结论）。

**修形态④ 之前**，第四类点全被记进 **tag 0**（修前 2235 处），于是"某 tag 只有 N 处"的
结论**系统性偏低**。修后（`_tag_after_base()`，见 `tools/addr_probe.py`）：

* tag 0 **2235 → 2106**（−129）；全仓 materialize 站点总数 **3379 不变**（没有丢点，只有换桶）；
* 129 处换桶落在 **33 个 tag** 上，最大三处：tag 1 +50、tag 6 +10、tag 3 +7；
* 逐 tag 对照 `fixtures/tag_counts83.tsv`（`before`/`after`/`delta`），逐站点 `fixtures/tag_sites83.tsv`
  （`tag_legacy` 列 = 修前口径，所以这份夹具能同时复现修前/修后）；
* 复跑：`../.venv/bin/python tools/addr_probe.py tags --counts fixtures/tag_counts83.tsv --tsv fixtures/tag_sites83.tsv`
  —— 自带 4 条正对照（tag 42 `0x3f20f0`、tag 41 `0x3f1b30`、tag 44 生产点 + 2 消费者、tag 15 形态④ `0x474b8d`）。

**构建覆盖（照实写，2026-11-10 任务 91 更正）**：本机**四份构建都在** ——
`.reference/steam/2026-08-28/libgraphwarrust.so`（**x86-64**，本文全部数字的来源；`upstream/`、
`analysis-repo/`、`game/` 都是它的符号链接，sha256 前 16 位 `9a53811518e74b75`）、
`.reference/steam/android-2.0.60/libgraphwarrust.so`（**arm64**）、
`.reference/windows/graphwarrust-2.0.60.dll` 与 `.reference/windows/graphwarrust-early2026.dll`（**PE/x86-64**）。
⚠ 任务 83 当时写的"`windows-2.0.60` / `windows-early2026` 本机**不存在**、全量复扫只覆盖 x86-64"
**已过期**（两份 DLL 就在 `.reference/windows/`，`tools/pe_dis.py` 早就在用）。任务 91 因此补了
`addr_probe.py tags --pe <dll>`（同一套判据、PE 后端），**四份里跑了三份全量 + arm64 定点**，
跨构建读数见 §7.1.1b 末尾。
arm64 侧只做了定点抽查（`arm64_sym.py find 'add_soldier'` + capstone AArch64 解码
`GraphwarGameStateManager::add_soldier_to_player`）：该函数在 arm64 上也构 `0x8000…0038`
（= tag 56，`0x4ab0a0`/`0x4ab124`/`0x4ab274` 的 `mov x8,#0x38` + `movk x8,#0x8000,lsl#48`），
与 x86 的 2 处同址功能（`0x475113`/`0x4751ff`）互证；**tag 15 的 arm64 构造点未找到（未知）**。

**互验（17/17）**：形态④ 修好后，扫描器在名字↔tag 分派函数 `0x3d38f0` 体内认出 **17** 个 tag word，
tag 集合 = `{3,4,22,29,34,35,50,51,52,53,54,55,59,60,64,70,71}`，与 §7.2 表「tag」列的 17 行
**完全一致**（那 17 行的 tag 是从 `%ebx` 判别值独立推出的）⇒ 本节结论与扫描器互相背书。

#### 7.1.1b 形态③′：**③ 之后再修饰一次**（2026-11-10，任务 91）

LLVM 有时先把 tag 立即数算成**基支**，再在别的支上用一条小立即数指令把它推到**目标 tag**
（两支共用同一段提交代码），于是"算完即记账"会把两支记进同一个桶：

```text
0x468e93  movabs rax, 0x8000…033                          ⇒ tag 51（skin）
0x468ef8  movabs rcx, 0x8000…033 + 0x468f02 add rcx, 2    ⇒ tag 53（face）  修前记 51
0x469035  movabs rdx, 0x8000…033 + 0x46903f or  rdx, 4    ⇒ tag 55（hat）   修前记 51
```

**判据**（代码：`_mod_after()` / `_tag_after_form3()` / `_game_side()`，`tools/addr_probe.py`）：

1. **算术部分与形态④ 同一套**：只认 movabs 之后**第一个写同一寄存器**的指令，且必须是
   `add imm` / `or imm`（`0 ≤ imm ≤ 0x7f`，`or` 要求 `imm > 0`）/ `inc` / `lea [reg+disp]`；
   `add` 用加法、`or` 用**按位或**（基址非 0 时两者不等价）；结果必须 `≤ 0x7f`；
   值没变（`or` 撞已有位）不算修饰。
   **`add reg, -k` 一律不折** —— 那批（全库 **76 处**负立即数：`imm=-0x11` 61 处、`-2` 3、`-4` 3、
   `-5` 2、`-0xc` 2，其余 5 处各 1）是 std 把 `i64::MIN` 一族**拉回** `i64::MAX` 一族的哨兵算术；
   其余"撞到同一寄存器但不是修饰"的：`call` 230 / `mov` 127 / `movabs` 66 / `pop` 26 / `dec` 25 /
   `push` 16 / `lea`（形状不符）9 / `sub` 2 / `cmp` 2 / `add reg,reg` 1 / `movsxd` 1 / `bt` 1。
2. **一条正面证据（91 号新加，关键）**：该点所在函数的 `panic::Location` 投票必须指向 `src/*.rs`
   —— 算术形状**分不开**事件判别值和 std/依赖 crate 的哨兵算术：全库 35 处 positive 候选里
   **只有 3 处**落在有 `src/*.rs` 投票的函数里，另 **32 处**（`0x52c296`/`0x541e81`/`0x58e108`/
   `0x5b7bec`/`0x5b7c32`/`0x5eec9e`/`0x5ef274`/`0x5ef32d`/`0x5f631e`/`0x61fa32`/`0x6d9099`/
   `0x75ec1c`/`0x75ef87`/`0x75f724`/`0x769a60`/`0x76afd1`/`0x770dfc`/`0x7712d0`/`0x77320f`/
   `0x7790bc`/`0x780c81`/`0x7840b9`/`0x784211`/`0x7848ea`/`0x7848f9`/`0x784a81`/`0x78f829`/
   `0x78fded`/`0x81c1a9`/`0x81d2c5`/`0x81d689`/`0x81e7fd`）**一个投票都没有**，且全部落在
   被投票函数地址覆盖 `[0x3a2e10, 0x523c18]` **之外** ⇒ 折它们等于凭空造出 tag 2..16 的
   "构造点"（其中 `0x81c1a9` 那类还落在不是指令边界上的解码垃圾里）。**没有证据就不折**
   （照旧记 ③ 的基址 tag）—— 保守方向：本轮的改动**不会新增任何 tag 的构造点**。
3. **局限（照实记）**：`maybe_location()` 只解析 `src/` 开头的路径 ⇒ std / 依赖 crate 的 panic 点
   解析不出来 ⇒ "无投票"**不能**反证"不是 game 代码"（13430 个 FDE 里只有 527 个有投票）。
   这条判据只保证"折了的点一定在 game 模块里"，**不保证"game 里没有漏折的点"**。

**本轮全量读数**（`2026-08-28` x86-64，sha256 `9a538115…`）：

| 项 | 数 |
|---|---|
| materialize 站点总数 | **3379 → 3379**（一点没丢、没重复） |
| 形态计数 | `MAX+add 140 / MAX+inc 61 / movabs 3049→3046 / BASE+add 54 / BASE+or 25 / BASE+inc 41 / BASE+lea 9 / FORM3+add 2 / FORM3+or 1` |
| ③′ 候选（有正立即数的 `add/or/inc/lea`） | **35**（折 3 / 非 game 模块不折 32） |
| 无修饰的 ③ 站点 | 969（`mov`/`movabs`/`call`/`push`/`pop`/负立即数/超界…） |
| tag 桶数 | **67 → 66**（tag 62 变空，见下） |

**逐条点名：每一次计数变动**（"哪个 tag、多少→多少、因为哪条指令"）——只有这 3 处换桶：

| 站点（movabs） | 修饰指令 | 修前 tag | 修后 tag | 所在函数 / 模块 | 性质 |
|---|---|---|---|---|---|
| `0x469035` | `0x46903f or rdx,4` | **51**（4 处） | **55**（1→2 处） | `0x468d80` `graphwar_graphics_manager.rs` | **生产点**（`hat_graphics_info_event`，`call [0x9bac80]`） |
| `0x468ef8` | `0x468f02 add rcx,2` | **51**（同上） | **53**（1→2 处） | 同上 | **生产点**（`face_graphics_info_event`） |
| `0x473d04` | `0x473d0e add rax,9` | **62**（1 处） | **71**（1→2 处） | `0x473d00` `graphwar_game_state_manager.rs` | **消费点**（下一条 `0x473d12 cmp [rsi],rax`） |

⇒ 净变化：`tag 51 −2`、`tag 53 +1`、`tag 55 +1`、`tag 62 −1`、`tag 71 +1`（合计 0）；
**tag 62（`game_info_event`）的 materialize 点由 1 处变 0 处** —— 原来那唯一一处 `0x473d04`
其实是 `+9` 之后的 **71**，从来不是 62（与 §7.2 表里 `game_info_event` 那一行**没有 tag 列**
互相印证）。除此之外**其他 62 个 tag 的站点数一个都没动**（tag 0 = 2106、tag 15 = 46、
tag 23 = 28、tag 33 = 3、tag 37 = 1、tag 44 = 4、tag 35 = 2 …）。
`tag 37` 仍是 `0x4758b5` 一处、kind 仍是 `movabs` ⇒ **形态③′ 没有给 tag 37 造出构造点**
（`docs/06` §50 的硬结论不受影响，正相反：那条结论的前提之一"只有 1 处 materialize"逐址不变）。

**夹具与复跑**（83 那两份留作**历史快照**，当前口径看 91 这两份）：

```bash
export PY=<WS>/.reference/venv/bin/python
$PY tools/addr_probe.py tags --counts fixtures/tag_counts91.tsv --tsv fixtures/tag_sites91.tsv
# 列：n / before（①②③ 直写）/ after（五种全折）/ delta / after83（只折④）/ delta91（91 这轮净变化）
# 站点表 tag_sites91.tsv 的 kind 列多了 FORM3+add / FORM3+or / FORM3+inc / FORM3+lea，
# tag_site 列 = 那条**修饰指令**的地址（形态③′ 才有意义），tag_legacy 列 = 折之前的桶
```

正对照 **6 条**（`tags` 自带，红一条就说明扫法坏了）：tag 42 `0x3f20f0`、tag 41 `0x3f1b30`、
tag 44 生产点 `0x472470` + 2 消费者 `0x4bf09b`/`0x4e2dd4`、tag 15 形态④ `0x474b8d`、
**tag 55 形态③′ `0x469035`（要求 `tag_site == 0x46903f` 且 `kind == FORM3+or`）**、
**反面对照**：std 侧 `0x7840b9 movabs 0x8000…001 + or rax,2` 必须**仍记 tag 1**、不许冒出 tag 3。

**跨构建复核（四份构建，任务 91）**：同一套判据用 `tags --pe <dll>` 跑在 PE 上
（后端换成 `.pdata`/COFF 符号；game 侧判据 = 站点所在函数里**有** `graphwarrust` crate 的符号，
或它前面最近的符号名带 `graphwarrust` —— 两条取并。PE 没有 `panic::Location`，粒度比 ELF 粗，
**折出来的点数不能与 ELF 的 3 处直接比大小**）：

| 构建 | 站点总数 | ③′ 候选 | 折 | 91 这一轮的换桶 | 与 Linux 的对应 |
|---|---|---|---|---|---|
| `steam/2026-08-28`（ELF x86-64） | **3379 → 3379** | 35 | **3** | `51 −2 / 53 +1 / 55 +1 / 62 −1 / 71 +1` | —（基准） |
| `windows/graphwarrust-2.0.60.dll` | **8135 → 8135** | 27 | **4** | `51 −2 / 53 +1 / 55 +1 / 62 −1 / 63 −1 / 64 +1 / 71 +1` | **三处一一对应**：`0x102d1a`→53 / `0x102e4e`→55（`graphwar_graphics_manager::set_skin_graphics`，= Linux `0x468ef8`/`0x469035`）、`0x590c7`→71（`graphwar_game_state_manager::request_start_game`，= Linux `0x473d04`）；多一处 `0xe8acd` 63→64（`room_server_room_provider::process`，**依赖 crate**，PE 的符号归属把它算进 game 侧 ⇒ 这条是 PE 判据的已知粗粒度，不上 Linux） |
| `windows/graphwarrust-early2026.dll` | **3575 → 3575** | 67 | **21** | 见下（21 处几乎全在 `subscribe_to_event`） | 老构建把**每个订阅 tag** 都写成 `movabs 0x8000…001` + `add/or` ⇒ 折出来正好是 §7.2 那 17 个 tag word **加** `{28,42,46,48}`；**这是判据独立于构建的强旁证** |
| `steam/android-2.0.60`（arm64） | 未跑 | — | — | — | 工具 x86-only（`capstone` 后端 + `.eh_frame`/PE 解析都是 x86）；83 号已做定点抽查（tag 56），**tag 15 的 arm64 构造点仍未找到（未知）** |

early2026 的 21 处折叠**逐条落在订阅 tag 上**（RVA ⇒ tag）：`0xa4d8d`→35、`0xa5264`→3、`0xa52e1`→4、
`0xa5564`→22、`0xa5620`→29、`0xa569f`→50、`0xa5711`→34、`0xa5a3b`→71、`0xa5aa3`→51、`0xa5af7`→52、
`0xa5b4b`→53、`0xa5b9f`→54、`0xa5be9`→55、`0xa5c47`→59、`0xa5c9b`→60、`0xa5da8`→64、`0xa5e0b`→70
（17 处，全在 `graphwar_event_handler::GraphwarEventHandler::subscribe_to_event`）+ `0xf18d6`→28
（`graphwar_life_manager::set_queued_death`）、`0x1a3a0b`→42（`graphwar_obstacle_manager::queue_destroy_obstacle`）、
另 2 处是 `0x1581a7`→48 / `0x1581fe`→46（`graphwar_level_manager::setup_level`，基址 `0x8000…|10`）。
复跑：`$PY tools/addr_probe.py tags --pe .reference/windows/graphwarrust-early2026.dll`。

> **不在本工具口径里的已知形态**（别拿 `tags` 的读数当"全了"）：`lea` 到**另一个**寄存器
> （`movabs rbp,isize::MAX; lea rax,[rbp+0x3c]`）、先 `mov` 拷贝再补、多步累加、寄存器源
> （`or rax,rcx`）、先造低位再 `bts rax,0x3f` —— 这五类见 `docs/06` §50.3 与
> `tools/tag_ctor_gaps.py`。`LocalPlayer` 那 5 处发布正是第一类，`tags` 一个都不报（口径未变）。

**复扫新认出、但语义未定的站点**（只是"生产点位置"，不是本文 72 条名字的证据，交下一轮）：

| tag | 站点 | 所在函数 | 说明 |
|---|---|---|---|
| 15 | `0x474b8d` → `0x474b97 add rax,0xf` | `0x474a10` | `add_soldier_to_player` 内联发 `soldier_info_event`（`docs/16` §55.2②） |
| 56 | `0x475113`→`0x47511d add rax,0x38` / `0x4751ff`→`0x475209 add rax,0x38` | `0x474a10` | 同一函数体内还构了 2 处 `entity_effect_info_event` 判别值，**未定性** |
| 60 | `0x5193af`→`0x5193da add rax,0x3c` | `0x519350` | `graphwar_name_manager.rs` 里构 `name_info_event` 判别值，**未定性** |
| 6 | `0x45a580`→`0x45a5a3 add rax,6` | `0x45a560` | `graphwar_server_connection_handler.rs` 里构 `connection_removed_event`，**未定性** |
| 74 | `0x3d3656` → `0x3d3660 add rdx,0x4a` | `0x3d3630` | `graphwar_event_handler.rs` 的 hashbrown 探针值；**74 超出 `0..=73`**，是否真是判别值**未证** |

#### 7.1.2 历史结论复核（任务 83，**逐条点名** —— 不许无声改数）

`grep` 全库"某 tag 只有 N 处 / 共 N 处 / 全仓唯一"类断言，逐条按新口径复算：

| 出处 | 原断言 | 复扫读数 | 判决 |
|---|---|---|---|
| `docs/161` §2.2② 注 / C10 | 第四形态这批点被记进 tag 0，共 **2235 处** | tag 0 = **2106 处**（−129，换桶 129 处） | **数字要改**；"tag 0 混着第四形态"这个诊断**仍成立** |
| `docs/161` C10 | 旧工具眼里"tag 15 只有 **1 处**在 soldier 模块" | tag 15 全仓 **45 → 46 处**；新增的就是 `0x474b8d`（`0x474a10` 体内，`Location` 投票指向 `graphwar_game_state_manager.rs`），soldier_manager 自己的 `0x455570` 里那处 `0x455600` **不变** | **数字要改**（45→46）；"`add_soldier` 会发 (15)" **仍成立**，且现在工具直接给出 |
| `docs/161` §2.2④ | tag 33 的 materialize 只有 **3 处**（`0x3cab13`/`0x3caba7`/`0x470f3a`），没有订阅者 | tag 33 **仍是这 3 处**，地址一字不差 | **成立**（未变） |
| `docs/16` §55.2④ | tag 33 的 **3 处** materialize 没有订阅者 | 同上 3 处 | **成立**（未变） |
| `docs/06` §37 | 只有 **2 个** tag44 生产者；裸 `0x8000…2c` **2 处**且都是消费者 | tag 44 共 **4 处** = 生产 `0x4729be`/`0x472e35` + 消费 `0x4bf09b`/`0x4e2dd4`，地址不变 | **成立**（未变） |
| `docs/06` §37 | 同一套 `tags` 扫描报出 **40+ 个变体** | 修前 **59** 个 tag 桶 → 修后 **67** 个 | **成立**（更多） |
| 旧版 `docs/00` §0.4 第 4 条 | tag44 生产者"需换路子找" | 已在 `docs/07` §10 结案；"裸常量 2 处都是消费者"读数不变 | **已作废**（不是本轮推翻，是 `§10` 早就结案、00 没回填；本轮就地补注） |
| `docs/10` §15.5 | **arm64** 全量扫 tag 35 只有两处 | arm64 **未复扫**（工具 x86-only）；x86 侧 tag 35 **1 → 2 处**，新增那处 `0x3d4153` 在名字↔tag 分派函数里（tag word，不是生产者） | **未复核**；x86 侧"非分派构造点仍只有 1 处（`0x456377`）"与原意**同向** |
| `docs/02` §（TargetInfo） | 全二进制只有 **2 处**构造 `TargetInfo` | tag 23 修前修后**都是 28 处**（`0x46580e` 仍是其中之一） | **成立**（未变） |

**任务 91 的口径换成"五种形态"之后，上表 9 条逐条复算（第三次口径变化，2026-11-10）**：

| 出处 | 83 口径读数 | 91 口径读数 | 判决 |
|---|---|---|---|
| `docs/161` C10 / §2.2② | tag 0 = 2106 | **2106**（不动） | 成立 |
| `docs/161` C10 | tag 15 = 46 | **46**（不动） | 成立 |
| `docs/161` §2.2④ / `docs/16` §55.2④ | tag 33 = 3 处，地址 3 个 | **不变**（`0x3cab13`/`0x3caba7`/`0x470f3a`） | 成立 |
| `docs/06` §37 | tag 44 = 4 处（2 生产 + 2 消费） | **不变**（`0x4729be`/`0x472e35`/`0x4bf09b`/`0x4e2dd4`） | 成立 |
| `docs/06` §37 | `tags` 报出 **67** 个 tag 桶 | **66** 个（tag 62 变空） | **数字要改**：67 → **66**（唯一变动的一条，原因见 §7.1.1b 的逐条点名） |
| 旧版 `docs/00` §0.4 第 4 条 | 已作废 | 同上 | 不变 |
| `docs/10` §15.5 | arm64 未复核；x86 tag 35 = 2 处 | **未变**（tag 35 = 2） | 不变 |
| `docs/02` §（TargetInfo） | tag 23 = 28 处 | **未变**（28） | 成立 |
| `docs/06` §50（tag 37） | 1 处 `0x4758b5`、kind `movabs` | **逐址不变**（1 处、`movabs`） | **成立**，且 ③′ 没有给它新增构造点 |

⇒ **新增受影响条目：1 条**（`docs/06` §37 的"67 个 tag 桶"→ 66），其余 8 条读数不动。

---

### 7.2 全表（72 条，按判别值升序）

「相等测试」= 拿名字跟常量比的那条指令；「判别值@」= `mov $N,%ebx` 的地址；
「tag」= 该分支顺手拼出的 `Event` 前缀里的 tag word（只有 17 条有）。

| # | 名字 | len | 分支 | 相等测试 | 判别值@ | tag |
|---|---|---|---|---|---|---|
| 0 | `tick_event` | 10 | `0x3d392a` | `0x3d392a` | `0x3d394b` | — |
| 1 | `tick_request_event` | 18 | `0x3d3c7e` | `0x3d3c7e` | `0x3d4784` | — |
| 2 | `tick_reply_event` | 16 | `0x3d3f9c` | `0x3d3f9c` | `0x3d4798` | — |
| 3 | `subscribe_event` | 15 | `0x3d3fd1` | `0x3d3fd1` | `0x3d47df` | `0x8000…\|03` |
| 4 | `new_connection_request_event` | 28 | `0x3d43a0` | `0x3d43a0` | `0x3d484f` | `0x8000…\|04` |
| 5 | `new_connection_event` | 20 | `0x3d4184` | `0x3d4184` | `0x3d47f3` | — |
| 6 | `connection_removed_event` | 24 | `0x3d3e3d` | `0x3d3e3d` | `0x3d478e` | — |
| 7 | `connected_to_server_event` | 25 | `0x3d3bcd` | `0x3d3bcd` | `0x3d477a` | — |
| 8 | `new_player_request_event` | 24 | `0x3d3e3d` | `0x3d3e69` | `0x3d48e6` | — |
| 9 | `new_bot_request_event` | 21 | `0x3d44c4` | `0x3d44c4` | `0x3d4863` | — |
| 10 | `bot_added_event` | 15 | `0x3d3fd1` | `0x3d3ffc` | `0x3d48f0` | — |
| 11 | `change_team_request_event` | 25 | `0x3d3bcd` | `0x3d3bf9` | `0x3d48d2` | — |
| 12 | `remove_player_request_event` | 27 | `0x3d428b` | `0x3d428b` | `0x3d47fd` | — |
| 13 | `player_info_event` | 17 | `0x3d3b12` | `0x3d3b12` | `0x3d4770` | — |
| 14 | `entity_removed_event` | 20 | `0x3d4184` | `0x3d41b0` | `0x3d48fa` | — |
| 15 | `soldier_info_event` | 18 | `0x3d3c7e` | `0x3d3cad` | `0x3d48dc` | — |
| 16 | `add_soldier_request_event` | 25 | `0x3d3bcd` | `0x3d3c25` | `0x3d3c46` | — |
| 17 | `remove_soldier_request_event` | 28 | `0x3d43a0` | `0x3d43cc` | `0x3d490e` | — |
| 18 | `axis_mode_change_request_event` | 30 | `0x3d45f7` | `0x3d45f7` | `0x3d486d` | — |
| 19 | `function_mode_change_request_event` | 34 | `0x3d3952` | `0x3d3952` | `0x3d396a` | — |
| 20 | `turn_mode_change_request_event` | 30 | `0x3d45f7` | `0x3d4623` | `0x3d4922` | — |
| 21 | `time_mode_change_request_event` | 30 | `0x3d45f7` | `0x3d466d` | `0x3d468a` | — |
| 22 | `game_name_request_event` | 23 | `0x3d3a47` | `0x3d3a47` | `0x3d4766` | `0x8000…\|16` |
| 23 | `target_info_event` | 17 | `0x3d3b12` | `0x3d3b41` | `0x3d48c8` | — |
| 24 | `team_info_event` | 15 | `0x3d3fd1` | `0x3d401d` | `0x3d494a` | — |
| 25 | `remove_team_event` | 17 | `0x3d3b12` | `0x3d3b70` | `0x3d492c` | — |
| 26 | `pos_info_event` | 14 | `0x3d3c50` | `0x3d3c50` | `0x3d3c6b` | — |
| 27 | `life_info_event` | 15 | `0x3d3fd1` | `0x3d4041` | `0x3d4a3f` | — |
| 28 | `life_queued_death_event` | 23 | `0x3d3a47` | `0x3d3a73` | `0x3d48be` | — |
| 29 | `game_name_info_event` | 20 | `0x3d4184` | `0x3d41dc` | `0x3d4989` | `0x8000…\|1d` |
| 30 | `game_state_info_event` | 21 | `0x3d44c4` | `0x3d44f0` | `0x3d4918` | — |
| 31 | `game_start_request_event` | 24 | `0x3d3e3d` | `0x3d3e95` | `0x3d4940` | — |
| 32 | `function_fire_request_event` | 27 | `0x3d428b` | `0x3d42b7` | `0x3d4904` | — |
| 33 | `function_fire_event` | 19 | `0x3d40e0` | `0x3d40e0` | `0x3d47e9` | — |
| 34 | `function_update_request_event` | 29 | `0x3d46b8` | `0x3d46b8` | `0x3d471d` | `0x8000…\|22` |
| 35 | `function_info_event` | 19 | `0x3d40e0` | `0x3d410c` | `0x3d417a` | `0x8000…\|23` |
| 36 | `function_active_event` | 21 | `0x3d44c4` | `0x3d451c` | `0x3d49e4` | — |
| 37 | `function_points_event` | 21 | `0x3d44c4` | `0x3d4548` | `0x3d4a53` | — |
| 38 | `functions_calculated_event` | 26 | `0x3d397c` | `0x3d397c` | `0x3d4727` | — |
| 39 | `clear_obstacles_event` | 21 | `0x3d44c4` | `0x3d4574` | `0x3d4b17` | — |
| 40 | `add_obstacle_event` | 18 | `0x3d3c7e` | `0x3d3cdc` | `0x3d4936` | — |
| 41 | `destroy_obstacle_event` | 22 | `0x3d446d` | `0x3d446d` | `0x3d4859` | — |
| 42 | `queue_destroy_obstacle_event` | 28 | `0x3d43a0` | `0x3d43f8` | `0x3d49da` | — |
| 43 | `turn_info_event` | 15 | `0x3d3fd1` | `0x3d4057` | `0x3d4b03` | — |
| 44 | `effect_info_event` | 17 | `0x3d3b12` | `0x3d3b9f` | `0x3d3bc3` | — |
| 45 | `axis_mode_info_event` | 20 | `0x3d4184` | `0x3d4208` | `0x3d4a49` | — |
| 46 | `function_mode_info_event` | 24 | `0x3d3e3d` | `0x3d3ec1` | `0x3d4a35` | — |
| 47 | `turn_mode_info_event` | 20 | `0x3d4184` | `0x3d4234` | `0x3d4b0d` | — |
| 48 | `time_mode_info_event` | 20 | `0x3d4184` | `0x3d4260` | `0x3d4281` | — |
| 49 | `end_of_turn_info_event` | 22 | `0x3d446d` | `0x3d4499` | `0x3d44ba` | — |
| 50 | `skin_graphics_request_event` | 27 | `0x3d428b` | `0x3d42e3` | `0x3d49d0` | `0x8000…\|32` |
| 51 | `skin_graphics_info_event` | 24 | `0x3d3e3d` | `0x3d3eed` | `0x3d4af9` | `0x8000…\|33` |
| 52 | `face_graphics_request_event` | 27 | `0x3d428b` | `0x3d430f` | `0x3d4396` | `0x8000…\|34` |
| 53 | `face_graphics_info_event` | 24 | `0x3d3e3d` | `0x3d3f19` | `0x3d4b68` | `0x8000…\|35` |
| 54 | `hat_graphics_request_event` | 26 | `0x3d397c` | `0x3d39a8` | `0x3d48b4` | `0x8000…\|36` |
| 55 | `hat_graphics_info_event` | 23 | `0x3d3a47` | `0x3d3a9f` | `0x3d3b08` | `0x8000…\|37` |
| 56 | `entity_effect_info_event` | 24 | `0x3d3e3d` | `0x3d3f45` | `0x3d4bcd` | — |
| 57 | `turn_limit_info_event` | 21 | `0x3d44c4` | `0x3d45a0` | `0x3d4bb9` | — |
| 58 | `turn_count_info_event` | 21 | `0x3d44c4` | `0x3d45cc` | `0x3d45ed` | — |
| 59 | `name_request_event` | 18 | `0x3d3c7e` | `0x3d3d0b` | `0x3d4a2b` | `0x8000…\|3b` |
| 60 | `name_info_event` | 15 | `0x3d3fd1` | `0x3d4071` | `0x3d4baf` | `0x8000…\|3c` |
| 61 | `color_info_event` | 16 | `0x3d3f9c` | `0x3d3fb7` | `0x3d3fc7` | — |
| 62 | `game_info_event` | 15 | `0x3d3fd1` | `0x3d408b` | `0x3d4c50` | — |
| **63** | `game_heartbeat_event`（`0x3d38f0` 里**没有分支**，故本表前五列皆无；值由 §5.1 独立定出） | — | — | — | — | — |
| 64 | `game_removed_event` | 18 | `0x3d3c7e` | `0x3d3d3a` | `0x3d4ab2` | `0x8000…\|40` |
| **65** | `version_info_event`（`0x3d38f0` 里**没有分支**，故本表前五列皆无；值由 §5.1 独立定出） | — | — | — | — | — |
| 66 | `rank_request_event` | 18 | `0x3d3c7e` | `0x3d3d69` | `0x3d4b21` | — |
| 67 | `rank_info_event` | 15 | `0x3d3fd1` | `0x3d40a5` | `0x3d4c57` | — |
| 68 | `lock_request_event` | 18 | `0x3d3c7e` | `0x3d3d98` | `0x3d4bc3` | — |
| 69 | `lock_info_event` | 15 | `0x3d3fd1` | `0x3d40bf` | `0x3d40cd` | — |
| 70 | `chat_message_request_event` | 26 | `0x3d397c` | `0x3d39d4` | `0x3d3a3d` | `0x8000…\|46` |
| 71 | `chat_message_event` | 18 | `0x3d3c7e` | `0x3d3dc7` | `0x3d3e33` | `0x8000…\|47` |
| 72 | `ban_connection_request_event` | 28 | `0x3d43a0` | `0x3d4424` | `0x3d4463` | — |
| 73 | `clear_bans_request_event` | 24 | `0x3d3e3d` | `0x3d3f71` | `0x3d3f92` | — |

`0x3d4c50` 那条（`game_info_event`）的 `mov $0x3e,%ebx` 是**最后**一条，
它前面还写了一个 `movb $0x7,0x41(%rsp)`——`GameInfo` 的 9 个字段，与
`GAME_INFO_FIELD_COUNT = 9` 相容。〔观测〕

#### 7.2.1 与 `02-module-map.md` §10.1 的对账

- `02-module-map.md` 解出的 **22 条，22 条全对**（包括 `name_info_event`=60、`rank_info_event`=67）。
- 新增 **50 条**。
- `02-module-map.md` 留下的 4 条悬案，**3 条定死、1 条纠正**：
  - `team_info_event` = **24**（`02-module-map.md` 的 24/27 之争 → 24 对，27 是相邻 arm 的 `mov ebx`）；
  - `color_info_event` = **61**（`02-module-map.md` 猜 50，**错**：50 是 `skin_graphics_request_event`）；
  - `len=16` 分支里 `color_info_event` 与 `skin_graphics_request_event` **本来就是两条**，
    长度不同（16 vs 27），`02-module-map.md` 之所以混淆是因为把 50 记到了 16 字节的分支上。
- 顺带把 `02-module-map.md` §9.2 里 5 个"疑似"的请求事件全部证实：
  **59 `name_request_event`、50 `skin_graphics_request_event`、52 `face_graphics_request_event`、
  54 `hat_graphics_request_event`、66 `rank_request_event`**。
- 也把 `02-module-map.md` §13 未确定项 4 的「tag 7 / tag 8 是哪个事件」解掉：
  **7 = `connected_to_server_event`**、**8 = `new_player_request_event`**
  （`0x51a570` 的逻辑因此读得通了：被告知"已连上服务器"→ 记下自己的 connection id →
  发一条 `new_player_request`。**语义这一层仍是推断**，但两个 tag 值是逐位）。

---


### 7.3 那些数字是什么：`enum Event` 的判别值（不是 handler 下标）


`07-protocol.md` §4.6 的护栏：只有能证明是判别值才能改 `events.rs`。下面按"用途 / 取值范围 /
交叉核对"三条走，前两条是**直接证据**。

#### 7.3.1 判据 ①（用途，硬证据）：同一个 `N` 被写成 `Event` 的 tag word

`02-module-map.md` §3 已经**逐位**确立：`Event` 是 0x48 字节，`+0` 是
`0x8000000000000000 | discriminant` 的 tag word，消费者用**整 qword** 比较
（例：`0x51a581` `cmp qword [rsi], 0x8000000000000007`；`0x519030` 的
`lea rax,[r15+0xe]` = `0x8000…0e`）。

`0x3d38f0` 里 17 条分支把**同一个 `N`** 写成这个 tag word（§4.2）。
一个"handler 下标"不会以 `0x8000…|N` 的形态被放进 `Event` 的判别值位置——
除非"下标恰好等于判别值"对 17 条同时成立，而那样两个概念本来就没有区别。
⇒ **`N` 就是 `Event` 的判别值**。〔逐位〕

#### 7.3.2 判据 ②（用途，硬证据）：`N` 是订阅者表的 key，走的是 hash 查表不是数组下标

公共尾 `0x3d4c5c`：

```
3d4c5c  mov  %rbx,(%rsp)              ; key = N（裸判别值）
3d4c60  lea  0x28(%r15),%rbp          ; &self.map
3d4c6a  call 0x47e5f0                 ; hashbrown 查表
3d4cc6  imul $0x38,%r8,%r8            ; entry 步长 0x38 = 56 字节
3d4cca  cmp  %rbx,-0x38(%rax,%r8,1)   ; 比的是 key 本身
```

- 如果是"handler 下标"，形状会是 `mov rax,[table + N*8]; call rax`（**密集数组**）。
  实际是 `HashMap<u64, …>`（entry 56 B）——**没有任何按 `N` 索引的函数指针表**。
- 同一形状的 map 在 `0x3d3630` 也出现；那里拼了一个常量 key `0x800000000000004a`
  （`0x3d3656` `movabs $0x8000000000000000,%rdx` + `0x3d3660` `add $0x4a,%rdx` +
  `0x3d3664` `mov %rdx,(%rsp)`），即 **tag 74**。〔逐位：这两个字节〕
  `02-module-map.md` §10.2 把这个常量判为 `HashMap<u64, 订阅者集合>` 的 key；本文**复核了常量本身**，
  但没有重新推导 `0x3d3630` 后半段的语义（它的比较用的是 `%r14`，由 `0x3d3821`
  的 `xor $0x8000…` 重新算出来，作者没有跟到底）。
  ⇒ 「判别值池至少到 74」**推断**（缺：一个 `Event` 构造点或一个 `cmp qword […] 0x8000…|0x4a` 消费者）。

#### 7.3.3 判据 ③（取值范围）：`0..=73` 且**近乎稠密**

| 观察 | 值 |
|---|---|
| 取值集合 | `{0..=73} \ {63,65}`，共 72 个 |
| 单调 | 与 `.rodata` 里那段「按判别值排序」的名字串（`0x1bf537`，§4.4）**完全同序** |
| 缺号 | 只有 63、65；且全 `.text` 扫 `0x8000…\|63` / `…\|65` 的三种编码形态**一次都没有**。⇒ 这只能说明「没有构造点」，**不能**推出「值未知」—— 两条的值已由 §5.1 定死（63 = `GameHeartbeat`、65 = `VersionInfo`） |

枚举判别值天然是"声明序号"（这里因为 `0x8000…` 基址而写成 `0x8000… + 声明序号`），
所以"成组相邻 + 只缺两个号"完全符合；而 handler 下标没有理由这样成组
（`skin_graphics_request/info` 50/51、`face_*` 52/53、`hat_*` 54/55、
`rank_request/info` 66/67、`lock_*` 68/69、`chat_*` 70/71、`ban/clear_bans` 72/73
——成对相邻，正是枚举按作者手写顺序编号的样子）。〔逐位〕

#### 7.3.4 判据 ④（交叉核对）：**构造侧**与**名字侧**独立命中同一批数

| 构造点 | 写进 tag word 的常量 | 本次解出的名字 | 一致？ |
|---|---|---|---|
| `0x519350`（`name_manager::set_name`） | `0x8000…3c` = 60 | `name_info_event` = 60 | ✅ |
| `0x518f10`（广播全部名字） | `0x8000…3c` = 60 | 同上 | ✅ |
| `0x519030` / `0x454e80`（处理移除） | `0x8000…0e` = 14 | `entity_removed_event` = 14 | ✅ |
| `0x454d80` / `0x455090`（`rank_manager`） | `0x8000…43` = 67 | `rank_info_event` = 67 | ✅ |
| `0x519f40`（过滤 `player_info_event`） | `0x8000…0d` = 13 | `player_info_event` = 13 | ✅ |
| `0x455e30`（`function_manager::set`） | 35 | `function_info_event` = 35 | ✅ |
| `0x51a570` 处理 tag 7、发 tag 8 | 7 / 8 | `connected_to_server_event` / `new_player_request_event` | ✅ |

⇒ 名字侧（本文）与构造侧（`02-module-map.md` 已逐位验证的常量）**两套独立证据相交**，
交集上 7/7 一致。这是 `02-module-map.md` 说的"构造处 + 反查表两处独立命中"的**完整版**。〔逐位〕

#### 7.3.5 结论

**`0x3d38f0` 返回/写入的数字是 `enum Event` 的判别值，不是 handler 下标。**
⇒ 可以、并且必须据此改 `src/events.rs`。

---



### 7.8 逐事件核对：T53 连官服抓包（**观测**，2026-11-27）

三张证据表（**只提交解析后的文本**，pcap/二进制不进仓库）：

| 文件 | 内容 |
|---|---|
| [`fixtures/protocol_live_frames.jsonl`](../fixtures/protocol_live_frames.jsonl) | 1 717 条真帧（去重后）：方向 / 事件名 / tag / 负载 hex / sha256 / 解析出的字段与取值 / 时间戳 / 对端 |
| [`fixtures/protocol_zero_frame_events.tsv`](../fixtures/protocol_zero_frame_events.tsv) | 8 类「零真实帧」事件逐类判定（抓到几次 / 字段顺序 vs `WIRE_SPEC` / 差异 / 升档后该改什么） |
| [`fixtures/protocol_enum_domains.tsv`](../fixtures/protocol_enum_domains.tsv) | 7 个线上枚举的**实测取值全集** vs §5.2 已知集合 |
| [`fixtures/protocol_live_expected.tsv`](../fixtures/protocol_live_expected.tsv) | 给单测编译进来的真帧字节（`src/_scaffold/protocol.rs` 的 `SAMPLES` 期望值来源） |

采集路线：真客户端 `2.0.60`（`.reference/game/Graphwar.x86_64` + 真 `libgraphwarrust.so`，
sha256 `9a5381…`）→ 真 broker `69.164.213.144:42970`（`curl https://graphwar.com/graphwar_II_ip.txt`）
→ 三个场景：①自建本地服务器完整一局（锁/聊天/Bot/5 回合）②官服房间 `US Room 1`（`69.164.213.144:37933`）
完整一局直到 `EndingGame` ③broker 大堂 45 s ×2。探针 `tools/live_capture/live_wire.js` 只挂
`recv/send/sendto/recvfrom`（**不挂** `read`/`write`/`writev`，理由见该文件头"三条实测结论"）。

| 事件 | tag | 真帧 | 方向 | 与 §7.7 的键序 | 实测原文（正文已打码） |
|---|---|---|---|---|---|
| `LockInfo` | 69 | 2 | server→client | **一致** | `{"LockInfo":{"lock":true}}` / `{"lock":false}` |
| `LockRequest` | 68 | 2 | client→server | **一致** | `{"LockRequest":{"lock":true}}` / `{"lock":false}` |
| `ChatMessage` | 71 | 1 | server→client | **一致** | `{"ChatMessage":{"entity_id":228,"message":"<len=2>"}}` |
| `ChatMessageRequest` | 70 | 1 | client→server | **一致** | `{"ChatMessageRequest":{"entity_id":228,"message":"<len=2>"}}` |
| `GameRemoved` | 64 | 1 | broker→client | **一致** | `{"GameRemoved":{"game_address":"69.164.213.144:42409"}}` |
| `TurnLimitInfo` | 57 | 21（冻结语料） | 回放 | **一致** | `{"TurnLimitInfo":{"turn_limit":5}}`（另有 `1/6/10`） |
| `GameStateInfo` = `EndingGame` | 30 | 1 | server→client | **一致** | `{"GameStateInfo":{"game_state":"EndingGame"}}` |
| `GameHeartbeat` | 63 | **0** | — | — | 三会话 1 717 帧全无（见 `docs/06` §110.6） |
| `ClearBansRequest` | 73 | **0** | — | — | 客户端 UI 无此入口（`.pck`/`.so` 字符串里没有 ban 按钮） |
| `BanConnectionRequest` | 72 | **0** | — | — | 同上 |

**两条口径修正**（本轮实测得出）：

1. **`EndingGame` 不是线上事件**。`WIRE_SPEC`（74 条）与 §3.3 全表里都没有这个事件名，
   它是 `GraphwarGameState` 枚举的第 6 个取值（§5.2），线上形态就是
   `{"GameStateInfo":{"game_state":"EndingGame"}}`。任务书把它列进"8 类事件"是按"结局信号"讲的，
   严格按事件名核对应记作 **`GameStateInfo` 的一个取值**。
2. **`ClearBans` / `BanConnection` 的线上事件名带 `Request` 后缀**
   （`ClearBansRequest` tag 73 / `BanConnectionRequest` tag 72）。

**零差异**：6 类抓到的事件里，字段名、字段顺序、类型三类判据与 `WIRE_SPEC`
**逐项相同（0 处不一致）**，`docs/07` §3.3 全表一字未改。

## 8. 一回合的报文顺序（原 `43` / `46`）

> 全文：[`archive/43-turn-message-sequence.md`](archive/43-turn-message-sequence.md)、[`archive/46-full-turn.md`](archive/46-full-turn.md)。

### 8.1 抓包观测（真实对局，一个「被阻挡、没死人」的回合）

```text
FunctionInfo        (客户端提交的函数，修正前)
FunctionFire
GameStateInfo       CalculatingResults
FunctionInfo        (修正后，带 corrected_function 文本)
FunctionPoints
GameStateInfo       SynchronizingResults
QueueDestroyObstacle
FunctionActive
EffectInfo          ExplosionEffect
GameStateInfo       ExecutingResults
…（若干 TickReply）…
DestroyObstacle
…（若干 TickReply）…
TurnCountInfo
```

要点：

- 状态推进**夹在报文中间**：`CalculatingResults` 在函数提交之后、
  `SynchronizingResults` 在 `FunctionPoints` 之后、`ExecutingResults` 在爆炸之后；
- `QueueDestroyObstacle` 早于 `FunctionActive`；
- `DestroyObstacle` 晚于 `ExecutingResults`（要等若干 tick 之后才真正删除）；
- 有死亡的回合里，`LifeQueuedDeath` + `EffectInfo(DeathEffect)` 出现在
  `SynchronizingResults` 之后、`FunctionActive` 之前。

### 8.2 序列

```text
TurnInfo{player_id, soldier_id}            ← 轮到谁
EndOfTurnInfo{end_of_turn_tick, time_mode} ← 回合截止
GameStateInfo(WaitingForFunctions)         ← 等待提交

GameStateInfo(CalculatingResults)          ← 收到开火
FunctionInfo(修正后)
FunctionPoints{owner_id, start_x, start_y, end_x}
GameStateInfo(SynchronizingResults)
QueueDestroyObstacle{pos_x, pos_y, radius:0.5, tick}
FunctionActive{owner_id, active_tick}
EffectInfo(ExplosionEffect)
GameStateInfo(ExecutingResults)

TurnCountInfo{turn_count}                  ← 回合结束
（若某队全灭，紧跟 EndingGame）
```


## 9. 由结算生成协议事件（原 `31-event-generation`）

> 全文：[`archive/31-event-generation.md`](archive/31-event-generation.md)。

### 9.1 事件顺序（观测依据）

真实抓包里一次"打死人"的开火，去掉状态机消息（`GameStateInfo`、`TickReply`、
`FunctionActive`）后，顺序是：

```text
FunctionPoints
LifeQueuedDeath
EffectInfo(effect_type = DeathEffect)
EffectInfo(effect_type = ExplosionEffect)
```

若弹道**被障碍挡住**，还会有一条 `QueueDestroyObstacle`（位置 = 停止点）。


## 10. `EffectInfo`(44) 的两个生产者：`effect_type` 决定 `pos` 的来源（2026-11-08，`dispatch/26`）

> 本节补的是 §3.3 / §5.2 只写到"取值集合"的那一段：**`effect_type` 不只是个名字，
> 它把 `pos` 的语义一分为二**。完整取证与复跑命令见
> [`155`](archive/155-round-log.md) §36。

### 10.1 线上字段不变，语义分两路（逐指令）

| 站点 | 指令 | `effect_type` | `pos` 来源 |
|---|---|---|---|
| **A** `0x4729d6` | `0x472948 mov byte [rsp+0x84], 0` | **恒为 0 = `ExplosionEffect`** | `0x472865 movdqu xmm0,[rdx+rcx-0x10]` = **本进程点数组的末元素** |
| B `0x472e4d` | `0x472d75 movzx eax,byte [rcx+r8*8-4]` → `0x472e2e` | 记录里的一个字节（`Death`/`Spark`/`Ash`） | `[rsp+0xc0]` = 点位表（`PlanePosManager`，**线上写侧**） |

`EffectType` 的 0 = `ExplosionEffect` 见 §5.2（x86 `VARIANTS` + arm64 `visit_str` 双证）。

### 10.2 从报文本身就能分出是哪一路（**可复跑**）

```bash
$PY tools/posy_source_attrib.py --dir <回放目录>     # 退出码 0 = 正对照成立
```

| `effect_type` | `pos` 逐位等于某个实体 `PosInfo.pos` | 判读 |
|---|---|---|
| `ExplosionEffect` | 4.3%（55/1290） | 站点 A：**客户端自己算的点** |
| `DeathEffect` | 96.8%（519/536） | 站点 B：点位表 |
| `SparkEffect` / `AshEffect` | 100% / 100% | 站点 B |

⇒ **协议结论**：`EffectInfo` 这条报文里 `pos` 有两种语义，
"线上收到的坐标"**不等于**"别人算好的爆炸点"。爆炸点是**发送方自己点数组的最后一个采样点**，
接收方要逐位复现它（这就是 `archive/155-round-log.md` §36 要回答的"为什么差 1 ulp"）。
