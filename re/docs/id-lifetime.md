# 同配置连局的实体起始 ID 漂移与对象生命周期

本文核查 [12-rng.md](12-rng.md) §5 第 2 项记录的“同配置连打多局时实体起始 ID 偶尔漂移（如 `446/450/451`）”现象，对照 Linux 2.0.60 原版与本仓库复原端（基线 `3ae325c1`），给出 10 类取号账本、跨局对象/订阅生命周期与原版一致性的实证结论。

## 1. 一句话结论

- **原版机制已查清〔观测〕**：`446 / 450 / 451` 是**单进程内退出重开房间（`Exit -> LanLobby -> CreateGame`）**时，第 2 局 4 名士兵创建批的首个 `soldier_id`（对应首名玩家 `445 / 449 / 450`）。漂移并非源于泄漏或重复订阅，而是由两项原生行为叠加决定：
  1. **停服/断线清理时的隐藏死亡特效竞争（`+0` vs `+N_alive`）**：在 `GraphwarGameStateManager::handle_entity_removed_event`（Linux `0x476a20`，取号点 `0x476c8f`）与 `GraphwarSoldierManager::handle_entity_removed_event`（Linux `0x455720`）共同订阅 `entity_removed_event` 的 `HashMap<u32, Box<dyn FnMut(&GraphwarEvent)>>` 中，随机遍历次序决定谁先运行：
     - 若状态管理器先于士兵管理器运行，且士兵存活并已有坐标（`PosInfo`），则每名存活士兵在 `0x476c8f` 分配 1 个 `DeathEffect` ID；在单机退出场景下客户端已先断开（`stop_client` 早于 `stop_server`），这些 ID **不出现在任何 TCP 报文或回放文件中**。2v2 零发退出时贡献 **`+4`**（`446 -> 450`）。
     - 若士兵管理器先运行，士兵归属表已被清空，状态管理器跳过分配，贡献 **`+0`**（保持 `446`）。
  2. **上局实际执行的射击与命中特效（`+1` 爆炸 + `+h` 命中，以及延迟死亡时机）**：每条非空轨迹在 `0x472930` 分配 1 个 `ExplosionEffect`，每次命中在 `0x472d9f` 分配 1 个命中特效并写入 `LifeQueuedDeath`。
     - 当 2v2 首局已有 1 发射击命中 `h` 名士兵**且延迟死亡已落盘**（存活数变为 `4 - h`），退房时状态管理器先于士兵管理器运行，总特效增量为 **`1 + h + (4 - h) = 5`**（与命中人数 `h` 无关），第 2 局首个士兵恒为 **`451`**（本文在原版 `h=1` 与复原端 `h=0` 上均实测复现）。
     - 若恰在 `ExecutingResults` 期间、延迟死亡生效**前**退出，被命中士兵的 `alive` 仍为 `true`，状态管理器先运行将分配 `1 + h + 4 = 5 + h`（离线测试已验证 `h=1 -> +6`、`h=2 -> +7`）。
- **两项额外确认的原生生命周期现象〔观测〕**：
  1. **客户端侧（`is_server == false`）也会在 `0x476c8f` 分配本地死亡特效**：Linux `0x476a20` 在检查 `is_server`（`+0x11c`，位于 `0x476dc0`）之前就无条件执行 `0x476c8f`。双进程联机实测（`G7_two_process_remote`）显示，当远端玩家中途断线且宿主机本地客户端的 `entity_removed_event` 哈希序让状态管理器先于士兵管理器执行时，宿主机**主线程**同样从共享计数器分配 `+2` 个未上行广播（但会被本机录制器写入回放）的 `DeathEffect` ID。
  2. **`SynchronizingResults` 期间对端断线先结算后删人**：Linux `handle_connection_removed_event`（`0x477540`）先将 `EntityRemoved(player_id)` 入队，随后在 `0x47791b` 同步调用 `execute_results`（`0x472470`）。因此 `effect_explosion`/`effect_hit` 的取号严格早于后续出队 `EntityRemoved` 触发的 `effect_remove_death`，且刚被该发命中但尚未到达 `death_tick` 的士兵仍计作存活并再分配 1 个 `DeathEffect`（离线测试 `synchronizing_results_peer_disconnect_executes_results_before_entity_removed` 已证实）。
- **是否需要修改生产源码：不需要〔观测〕**：全部 68 轮活体进程对照（58 轮 Frida 全量取号追踪 + 10 轮无追踪回放对照）均通过全局与分阶段模 `2^32` 计数守恒校验（`58/58 conservation_ok = true, phase_conservation_ok = true`）。在全部 10 组配对确定性/固定熵对照（`G2b_same_room_skip`、`G2b_same_room_roster_edit`、`G4a`、`G4b`、`G4c_0shot`、`G4c_paired_1turn`、`G4d` ×2、`G6` ×2）中，原版与复原端的全部 10 类取号计数、全部 19 条启动后端订阅（顺序与调用方全同）、88 条服务端订阅（事件名与顺序全同）、69 条客户端管理器订阅（全同）、32 条录制器订阅（全同）、19 条重订阅多重集、逐阶段增量与最终计数器值**零分歧（`first_diff = null`）**。严禁通过重置全局计数器、固定初值或破坏原版回调语义来“消除”原版固有漂移。

## 2. 历史线索 `446 / 450 / 451` 溯源

〔观测〕通过 Git 历史追踪 `re/docs/12-rng.md` §5 第 2 项的原始来源，定位到提交 `767454e9`（`docs/113-hashmap-determinism.md`，后移入 `docs/archive/113-hashmap-determinism.md` 并在 `305fe5a3` 归档清理、`40e665cb` 浓缩写入 `12-rng.md`）：

- **脚本与进程模型**：单 Godot 进程运行原版 Linux 2.0.60，加载提交 `767454e9` 中的 `tools/probe_two_matches.gd` 与 `tools/capture_hashmap_order.js`。第 1 局为 `Battle -> CreateGame -> AddBot(档3) -> TurnTime×2 -> Start`（2v2 顺序回合，玩家 1 人 + 机器人 1 人，各 2 名士兵）；中途经 `PlayExitLongPress -> ConfirmPlayExitPopUp(Yes)` 退回 `LanLobby`，再按 `CreateGame` 重建第 2 局。
- **数字精确含义**：抓包源为本机回环 TCP `send/write` 帧。第 1 局创建批恒为玩家 `[229, 232]`、士兵 `[230, 231, 233, 234]`。记录中的 `446 / 450 / 451` 指**第 2 局 `SoldierInfo` 创建批的首个 `soldier_id`**（原文档 §3.2 共列 12 次运行：`p1..p3`、`q1..q2`、`r1..r5`、`s1..s2`）：
  - `p3`（未钉种，首局先手为真人 `p0`）：第 2 局士兵 `446, 447, 449, 450`（首名玩家 `445`）。
  - `r1`（钉哈希 B `aabbccddeeff00112233445566778899`，首局先手为真人 `p0`）：第 2 局士兵 `450, 451, 453, 454`（首名玩家 `449`）。
  - 其余 10 次（`p1, p2, q1, q2, r2..r5, s1, s2`，首局先手均为机器人 `p1`；注：原文档 §8 #2 笔误记为“其余 9 次”）：第 2 局士兵 `451, 452, 454, 455`（首名玩家 `450`）。
- **原始抓包文件现状**：当时的 `.json` 抓包文件存放在临时工作目录，未随提交入库，故无法重读原始字节；但依据同一配置与同一两套哈希种子（A=`00112233445566778899aabbccddeeff`、B=`aabbccddeeff00112233445566778899`）加上对照种子 C=`0102030405060708090a0b0c0d0e0f10`，本文在 Linux 2.0.60 与复原端双端均完整复现并闭环解释了全部三组数值（见本文 §5）。

## 3. 进程级计数器与 10 类取号点全表

〔逐位〕Linux 2.0.60 `0x9c10c0` 与 Android 2.0.60 `0x8b4378` 初值均为 `1`（由 `re/tools/id_maker_oracle.py --check` 验证 10 处 × 5 输入，夹具 `re/fixtures/id_maker_truth.jsonl` 60 行，SHA-256 `e38eea6b629b3506df9eb887b2c85e09dea55ece58780c7778bed87ab46604bf`；见 `re/docs/06-verification.md` §22）。扫描 Linux 2.0.60 全部 RIP 相对引用与 `.rela.dyn` 重定位，命中 `0x9c10c0` 恰好以下 10 处（0 条间接指针重定位）：

| 账本类别 | Linux `lock xadd` | Android `ldxr` | 复原源码位置 | 执行线程角色 | 是否上行/广播至 TCP |
|---|---|---|---|---|---|
| `backend_sub` | `0x514b59` | `0x406ebc` | `src/graphwar_backend.rs:156` | 主线程 | 否（本地订阅表键） |
| `event_sub` | `0x3d4e15` | `0x4882d4` | `src/graphwar_event_handler.rs:305` | 服务端线程 / 主线程 | 否（事件处理器桶键） |
| `tcp_accept` | `0x45b0f0` | `0x48c6d4` | `src/graphwar_server_connection_handler.rs:229` | 服务端线程 | 握手后经 `NewConnection` 可见 |
| `player` | `0x473a54` | `0x4a991c` | `src/graphwar_player_manager.rs:136` | 服务端线程 | 是（`PlayerInfo`） |
| `soldier` | `0x474b55` | `0x4aabc0` | `src/graphwar_soldier_manager.rs:94` | 服务端线程 | 是（`SoldierInfo`） |
| `target` | `0x46f389` | `0x4a5770` | `src/graphwar_target_manager.rs:74` | 服务端线程 | 是（`TargetInfo`） |
| `start_sync_conn` | `0x46f6a6` | `0x4a5b64` | `src/graphwar_game_state_manager.rs:433` | 服务端线程 | 服务端队列合成 `5/6`，无流接收 |
| `effect_explosion` | `0x472930` | `0x4a89a4` | `src/graphwar_game_state_manager.rs:696` | 服务端线程 | 是（`EffectInfo`） |
| `effect_hit` | `0x472d9f` | `0x4a8c68` | `src/graphwar_game_state_manager.rs:725` | 服务端线程 | 是（`EffectInfo`） |
| `effect_remove_death` | `0x476c8f` | `0x4acf78` | `src/graphwar_game_state_manager.rs:1189` | **服务端线程及主线程** | 服务端在线时广播；停服退房或客户端本地触发时不广播 |

## 4. 对象与订阅生命周期账本

〔观测〕基于 `re/tools/id_lifetime_probe.py --suite` 实采的 68 轮运行（结果存档于 `re/fixtures/id_lifetime_ledger.jsonl`，SHA-256 `620388a4e69862f6ba303309fd36611105856fa0bb8c9b9879ca5219a3ec8bcf`），各阶段增量与对象去留如下：

| 阶段 | 保留/复用对象 | 新建/销毁对象 | 计数器增量（十类拆分） | 备注 |
|---|---|---|---|---|
| **1. 启动 `ready`** | `GraphwarBackend.subscriptions` 常驻整进程（19 项，无退订接口） | 6 个 UI 控制器各注册固定条目：`EntityDrawer`(6)、`EffectDrawer`(2)、`GraphwarPlane`(3)、`GraphwarSetupControl`(2)、`GraphwarPlayScreenControl`(2)、`GraphwarAudioControl`(4) | `+19`（`backend_sub=19`，ID `1..=19`） | 原版与复原端 19 条调用者、事件名与顺序**逐项全同** |
| **2. 本机建房 `CreateGame`** | 复用后端 19 条登记（`backend_sub=0`） | 新建 `game_server_thread`（20 管理器 79 + 房间信息 9 = `88`）；新建 `GraphwarGameClient`（22 管理器 `69`）+ `GraphwarGameRecorder`（`32`）；`resubscribe_to_events` 为 19 条登记各挂 1 条转发器（`19`）；服务端 `accept` 本机连接（`1`） | `+209`（`event_sub=208, tcp_accept=1`，ID `20..=228`） | 88 条服务端与 69+32 条客户端订阅顺序原版与复原端全同；19 条转发器按后端 `HashMap` 遍历序挂接 |
| **3. 准备室建人/加 Bot（2v2）** | 玩家、士兵随房间生命周期保留 | 真人玩家 +2 士兵（`3`）；Bot 玩家 +2 士兵（`3`） | `+6`（`player=2, soldier=4`，ID `229..=234`） | 减兵不取号；增删士兵/重加 Bot 各自按创建时刻取新号 |
| **4. 开局同步 `start_game`** | 复用全部玩家/士兵 | 合成临时连接 `NewConnection`/`ConnectionRemoved` 共用 1 号 | `+1`（`start_sync_conn=1`，ID `235`） | 战役关另在开局前生成靶子（`level_7`: `target=1`） |
| **5. 局内射击与结算** | 复用全部管理器与实体 | 每条轨迹终点 `+1` `effect_explosion`，每次命中目标 `+1` `effect_hit` | `+(E_expl + E_hit)` | 仅发生在 `execute_results` |
| **6a. 原房续局（`EndingGame -> 300 tick -> Setup -> Start` 或 `-skip`）** | 服务端、客户端、120 客户端订阅、88 服务端订阅、全部玩家与士兵 ID **全部留存** | 不重建服务器/客户端/玩家/士兵；每局仅重生成地形并调用 `start_game` | 每续开 1 局仅 **`+1`（`start_sync_conn`）** + 局内特效 | 玩家/士兵起始 ID **零漂移** |
| **6b. 退回大厅并重开（或战役自动退回）** | 仅 `GraphwarBackend.subscriptions`（ID `1..=19`）留存 | `stop_client` 断链并丢弃旧客户端（120 订阅全释放）；`stop_server` 停服并释放旧服务端（88 订阅全释放）；停服触发 `ConnectionRemoved` 或 `remove_all_players` 派发 `EntityRemoved` | 退房期 **`+0` 或 `+N_alive`**（`effect_remove_death`，取决于 `HashMap` 序与存活有坐标士兵数）；重建下房再 **`+209`** | 2v2 零发退房后下局首名士兵 = `230 + 6 + 1 + 209 + Δ_exit` = `446`（`Δ=0`）或 `450`（`Δ=4`） |
| **7. 回放播放与检查点跳转** | 复用后端 19 条登记 | `start_client_to_replay` 建离线客户端（`69`）+ `resubscribe`（`19`），**不装录制器**；`⏭`/`⏮︎` 不重建客户端 | 每次打开回放 **`+88`（`event_sub=88`）**；跳转 **`+0`** | 见 `re/docs/06-verification.md` §31、§33 |
| **8. 远端客户端独立进程** | 仅持有客户端侧与 19 条后端登记 | 每次 `Join` 新建客户端（`69+32+19=120`）；不运行服务端 | 启动 `19` + 入房 `120` = `139`（`counter_final=140`） | 仅当观察到他人退房且本机 `gsm < soldier_mgr` 时额外分配本地 `effect_remove_death` |

### 4.1 跨线程次序不确定区间

〔观测〕实测与静态反汇编确认两处跨线程竞争窗口（两处均同时存在于原版 Linux 2.0.60 与复原端）：

1. **`tcp_accept`（`0x45b0f0`）与 19 条 `resubscribe_to_events`（`0x3d4e15`）的交错**：Linux `0x515590`（`start_client_to_local_server`）先在 `0x5155ad` 等待服务端完成 88 条装配并回报端口（严格有序屏障），再依次创建客户端（`69`）与录制器（`32`），随后在 `0x515666` 启动 TCP 连接线程，**之后**才在 `0x5156eb` 调用 `0x514d80` 执行 19 次 `resubscribe_to_events`。因此 `tcp_accept` 落点区间为 **`[base + 189 .. base + 208]`**（首房为 `[209 .. 228]`）。在当前 68 轮台账中全部本机房间落于上界 `base + 208`（均满足 `in_interval = true`）；早期一次实测（`607628fa` `g4b_seedC_0shot` 原版）直接命中过区间内部交错：`server#1` 的 `tcp_accept` 拿到 **`221`**，随后主线程继续拿到 7 条转发器 ID `222..=228`。由于 `NewPlayerRequest` 必在主线程 `resubscribe_to_events` 返回后才发送，此交错**不改变首名玩家 ID（仍为 `229`）**，但会改变 `connection_id` 本身及其在服务端连接/封禁哈希表中的键值。
2. **退房时 `ConnectionRemoved`（服务端读到 TCP EOF）与 `remove_all_players`（服务端收到 `stop` 命令）的先后**：`stop_client`（`0x5147f0`）总先于 `stop_server`（`0x514860`）关闭套接字。无论服务端先在 tick 中读到 EOF 触发 `handle_connection_removed_event`，还是先收到 `stop` 跳出循环执行 `0x45278e`（`remove_all_players`）与 `0x45279b`（`process_events`），两条路径都会派发 `EntityRemoved(player_id)`，并受同一张 `entity_removed_event` 回调哈希表次序支配。

## 5. 实验矩阵、单变量反例与双端对比

### 5.1 环境与二进制指纹

| 项目 | 值 / SHA-256 |
|---|---|
| 比较基线 / 分支 | `3ae325c1e00dea0ff217335f029aad2b394656f9` / `codex/gemini-boost-id-lifetime` |
| 引擎 | `Godot_v4.7.2-stable_linux.x86_64` (`8d106cbe6144c2dc7e881d61d2429c1a8a76e6b22ef48bd5e48dcf934953f71e`) |
| 原版 PCK | `Graphwar.pck` (`24fe9ec5c61415eb1ddcd3441c47bea84739a6a916e18817d660b1d54d9bbe7a`) |
| 原版 Linux 动态库 | `libgraphwarrust.so` 2.0.60 (`9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187`) |
| 复原端动态库 | `client/libgw2_rebuild.so` (`eac85fcb639cfed149c8a779ce09c8d64153566ce9d2507cf2bfab0c8a8c1570`) |
| 主场景 | `client/scenes/main.tscn` (`9df044cea4af575cb8a50d0cb851682e6705e1571e458bd98def52e75d68a8b0`) |
| 启动与隔离参数 | 回环独占网络命名空间、`--headless --max-fps 60 --broker-address=127.0.0.1:9 --crash-report-address=127.0.0.1:9`、每轮独立 `HOME/XDG_*`、`campaign.save` 默认不存在（仅 `G5/G8_camp` 显式预置 `level_20` 以解锁 1 回合上限的 `level_7`） |

### 5.2 68 轮对照总表（`re/fixtures/id_lifetime_ledger.jsonl`）

〔观测〕全部 58 轮 Frida 追踪均通过全局与逐阶段模 `2^32` 严格双射守恒检查（`58/58 conservation_ok=true, phase_conservation_ok=true`，零遗漏、零重复、零未知类别、零脚本报错）；10 轮无追踪对照（`G8`）直接读取回放文件验证无观测扰动：

| 组别 | 路径与变量 | 轮数 × 局数 | 原版观测 | 复原端观测 | 结论 |
|---|---|---|---|---|---|
| `G1_restart_proc` | 每局重启进程（2v2 顺序，快速退出） | 2 轮 × 3 进程 | 6/6 首局 `p=[229,232], s=[230,231,233,234], sync=235`；5 次 `final∈{236,240}`，1 次（`r2_m2`）退前机器人刚完成 1 射得 `expl=1, rm=4, final=241` | 6/6 首局 `p=[229,232], s=[230,231,233,234], sync=235`；退服 `final∈{236,240}`（5 次 `236`、1 次 `240`） | 新进程完全确定，退出隐藏特效按哈希序 `+0/+4` |
| `G2_same_room_rematch` | 同进程原房打完续局（1v1 同时回合，自动瞄准） | 2 轮 × 3 局 | 2/2 仅 1 台服务端、`event_sub=208`、`p=[229,232]` 跨 3 局不变、3 次 `sync`；退房 `rm_death=0` | 2/2 仅 1 台服务端、`event_sub=208`、`p=[229,232]` 跨 3 局不变、3 次 `sync`；退房 `rm_death∈{0,1}` | **原房续局零实体 ID 漂移** |
| `G2b_same_room_skip` | 同房 `-skip` 续局（同时回合，钉 Seed A） | 1 轮 × 3 局 | `event_sub=208`、`sync=[235,236,237]`、`expl=[]`、`rm=[238..241]`、`final=242` | 同原版，**`first_diff = null`**（`final=242`） | `-skip` 每局仅 `+1` `start_sync_conn`，双端零分歧 |
| `G2b_same_room_roster_edit` | 同房准备室删兵/加兵/删 Bot/重加 Bot（同时回合，钉 Seed A） | 1 轮 × 1 局 | `p=[229,232,236]`、`s=[230..235,237,238]`、`sync=[239]`、`rm=[240..243]`、`final=244` | 同原版，**`first_diff = null`**（`final=244`） | 删兵不取号，补兵/重加 Bot 依次取新号，双端零分歧 |
| `G3a_exit_recreate_after_end` | 同进程打完回准备室 -> 退大厅 -> 重建房间（1v1） | 2 轮 × 3 局 | 每局若剩 1 名存活士兵，退房按哈希序分配 `0` 或 `1` 个未广播 `DeathEffect` | 同原版；`r2 server#2` 实测双杀平局（`hit=2`，0 存活）时即使 `gsm < soldier_mgr` 仍 `rm_death=[]` | **完局后退房按实际存活数触发 `+N_surviving` 漂移** |
| `G3b_exit_recreate_midmatch` | 同进程中途强退 -> 退大厅 -> 重建房间（2v2 零发，自然熵） | 2 轮 × 3 局 | 3 局跨房出现 `450->666` 跃迁（`rm_death` 均 `in_tx=false, in_rx=false`） | 3 局跨房出现 `446->666` 与 `450->666` 跃迁 | 与历史现场一致 |
| `G4a_pin_seedA_0shot_450` | **钉哈希 A + ChaCha，0 发强退** | 1 轮 × 2 局 | `s1 rm=[236..239]` -> `m2 s=[450,451,453,454]`，`final=460` | `s1 rm=[236..239]` -> `m2 s=[450,451,453,454]`，`final=460` | **`first_diff = null`**，逐位复现 `450` |
| `G4b_pin_seedC_0shot_446` | **单变量仅换哈希 C + 同 ChaCha，0 发强退** | 1 轮 × 2 局 | `s1 rm=[]` -> `m2 s=[446,447,449,450]`，`final=452` | `s1 rm=[]` -> `m2 s=[446,447,449,450]`，`final=452` | **`first_diff = null`**，单变量证成 `446` vs `450` |
| `G4c_pin_seedB_0shot_450` | **钉哈希 B + ChaCha，0 发强退** | 1 轮 × 2 局 | `s1 rm=[236..239]` -> `m2 s=[450,451,453,454]`，`final=456` | `s1 rm=[236..239]` -> `m2 s=[450,451,453,454]`，`final=456` | **`first_diff = null`**，复现历史 `r1=450` |
| `G4c_pin_seedB_1shot_451` | **钉哈希 B，档 3 机器人首局 1 射强退** | 1 轮 × 2 局 | 钉 `CHACHA_PIN`：`h=1`（`hit=236, expl=237, rm=[238..240]`，和=5）-> **`m2 s=[451,452,454,455]`**（`final=461`） | 钉 `CHACHA_PIN_REBUILT_BOT1`（见下说明）：`h=0`（`expl=236, rm=[237..240]`，和=5）-> **`m2 s=[451,452,454,455]`**（`final=462`） | **双端实测证成 `1+h+(4-h)=5` 与历史 `451`** |
| `G4c_paired_1turn_exit` | **双端同种 1 回合射击后强退（同时回合，档 0 机器人）** | 1 轮 × 2 局 | `s1 expl=[236,237], rm=[238..241]` -> `m2 s=[452,453,455,456]`，`final=460` | 同原版，**`first_diff = null`**（`final=460`） | 同种 1 回合双端完全一致 |
| `G4d_ablation_exit_setup` | **消融对照：未点 `Start` 直接在准备室退房** | 2 轮 × 3 房 | 即使 `er_cb=['gsm','soldier_mgr']`，`rm_death` 恒为 `0`，`final=665`，3 房恒 `229/444/659` | 同原版，2 轮均 `final=665`，**`first_diff = null`** | 证成 `PosInfo` 存在是 `effect_remove_death` 必要条件 |
| `G5_campaign_consecutive` | 战役 `level_7`（1 回合上限自动结算退回） | 2 轮 × 3 局 | 每局 `target=1, expl=1`，`tx/rx` 首靶均 `232`、首效均 `234`，退服 `rm_death∈{0,1}`（`final=666`） | 同原版，`tx/rx` 首靶 `232`、首效 `234`，`rm_death∈{0,1}`（`final∈{665,666}`） | 战役连局每次重装，同样受 `+0/+1` 隐藏特效漂移影响 |
| `G6_replay_playback` | 回放列表播放 + `⏭`/`⏮︎` 跳转 + 退出 | 2 轮 × 3 次 | 2/2 均 `backend_sub=19, event_sub=264 (=3×88), final=284` | 2/2 均 `backend_sub=19, event_sub=264, final=284` | **`first_diff = null`**，回放无录制器且跳转零取号 |
| `G7_two_process_remote` | 双进程联机（Host + Remote，远端中途退房） | 2 轮（4 进程/端） | Remote 恒 `final=140 (19+120)`；Host `r2` 实测 `cli_rm=[239,240]`（主线程分配）与 `srv_rm=[237,238,241,242]`（`final=243`） | Remote 恒 `final=140 (19+120)`；Host `r1/r2` 均实测 `cli_rm=[239,240]` 与 `srv_rm=[237,238,241,242]`（`final=243`） | 证实客户端非服务端角色亦执行 `0x476c8f` |
| `G8_uninstrumented` | **无 Frida 对照**（中途强退、战役、原房续局） | 5 组 × 2 端 = 10 轮 | 中途强退出现 `446`（r1）与 `450`（r2）；战役 `445`；原房续局玩家恒 `[229,232]` | 中途强退 `446`（r1/r2）；战役 `444`；原房续局恒 `[229,232]` | **排除 Frida 观测扰动** |

> **关于 `G4c_pin_seedB_1shot_451` 复原端使用 `CHACHA_PIN_REBUILT_BOT1` 的说明〔观测〕**：在相同 `SEED_B + CHACHA_PIN` 下，原版与复原端生成的 `AddObstacle` 障碍坐标逐位相同、首构造的 `GraphwarEventHandler` 哈希序（`er_cb`）也完全一致；但由于复原端各管理器内部 `HashMap` 构造次序与原版存在少量 `RandomState` `k0` 序号偏移（即 `re/docs/12-rng.md` §5 第 3 项已知未映射项），`PlayerManager` 桶序由 `[232, 229]` 翻转为 `[229, 232]`，导致复原端首局先手落在真人 `229` 而非机器人 `232`。换用 `CHACHA_PIN_REBUILT_BOT1`（`0000...0001`）仅旋转先手至机器人 `232` 后，即便未开优化的调试库 `client/libgw2_rebuild.so` 也在 12 s 窗口内完成档 3 机器人首射并稳定复现第 2 局士兵 `[451, 452, 454, 455]`。

## 6. 复跑命令与验收边界

### 6.1 可复跑命令

探测工具拆分为入口 `re/tools/id_lifetime_probe.py` 与两个辅助模块（`re/tools/id_lifetime_templates.py` 存放 Frida/Godot 驱动模板，`re/tools/id_lifetime_analysis.py` 存放离线账本分析、对拍与校验逻辑）。在隔离回环命名空间下从仓库根执行（离线只用本地二进制与依赖）：

```bash
# 1. 离线核验已提交的 68 轮双端台账与 10 处原版机器码取号真值
.reference/venv/bin/python re/tools/id_maker_oracle.py --check
.reference/venv/bin/python re/tools/id_lifetime_probe.py --check

# 2. 快速活体双端对照（Seed A -> 450 vs Seed C -> 446，原版与复原端 zero-diff，约 20 s）
unshare --user --map-root-user --net bash -ec 'ip link set lo up
  exec .reference/venv/bin/python re/tools/id_lifetime_probe.py --live-smoke'

# 3. 完整复跑 68 轮双端实验矩阵（重写台账并在工作目录输出原始日志与 SHA256SUMS）
unshare --user --map-root-user --net bash -ec 'ip link set lo up
  exec .reference/venv/bin/python re/tools/id_lifetime_probe.py --suite'

# 4. 离线 Rust 回归测试（含 u32 回绕、延迟死亡前退出、SynchronizingResults 断线、客户端侧死亡特效、446/450/451 与台账校验）
cargo test --offline --test id_maker_truth --test id_lifetime_truth
```

### 6.2 已知可观测边界与未覆项〔未知〕

1. **公网 Broker / 远程撮合与 Android / Windows 真机**：本次实验全部在 Linux x86-64 本地回环命名空间内完成；Android 2.0.60 仅在 `id_maker_oracle.py` 层面核验 10 处取号指令一致，未在 Android/Windows 真机运行多局连打〔未知〕。
2. **各业务 `HashMap` 的 `RandomState` 构造序号对齐**：如 §5.2 所述，`GraphwarEventHandler` 在固定种子下双端序一致，而 `PlayerManager` 等后续管理器的 `k0` 序号在未建立完整映射表（`re/docs/12-rng.md` §5 第 3 项）前仍存在跨实现偏移〔观测〕。
3. **极端真机活体路径**：`SynchronizingResults` 期间对端断线、`ExecutingResults` 延迟死亡生效前退出与 `u32::MAX -> 0` 回绕均已在离线 Rust 验收测试（及 Linux `0x47791b` / `0x476c8f` 反汇编与 `id_maker_oracle.py`）中核验，尚未在双进程实时 TCP 竞态或连续运行超过 `2^32` 次取号的活体 Godot 进程中直接触发〔未知〕。
