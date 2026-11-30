# 02 · 模块地图

来源：`.so` 里 Rust panic 保留的 `src/<file>.rs:<line>` 字符串。
共约 **90 个 `graphwar_*.rs`** 模块。下表"职责"列除标注【已验证】者外均为
**按模块名与行号规模推断**，不构成行为结论。

## 1. 核心算法（已验证）

| 模块 | 行号下界 | 已知地址 | 职责 |
|---|---|---|---|
| `graphwar_function_input.rs` | ≥519 | `0x4ed670` 解析 | 文本 → 前缀 token【已验证】 |
| （求值器，同源） | — | `0x4eb9d0` | token → f64【已验证】 |
| （常量折叠） | — | `0x4eb830` | 纯常量子树折叠【已验证】 |
| `graphwar_path_calculator.rs` | ≥86 | `0x3c2530` | 点序列采样【已验证】 |
| `graphwar_shot_calculator.rs` | — | `0x3c2bc0` | 开火结算【调用链已验证】 |
| （修正常数） | — | `0x3c5f70` / `0x3c5c50` | `c = y0 − f(±x0)`，拼 `"f(x)+c"` 串 |

## 2. 场景与坐标

| 模块 | 职责（推断） |
|---|---|
| `graphwar_root_node.rs` (≥1302) | 主场景节点，游戏总控，规模最大 |
| `graphwar_plane.rs` | 坐标系、绘制 |
| `graphwar_plane_pos_manager.rs` | 坐标↔位置换算 |
| `graphwar_draw_util.rs` | 绘制工具 |
| `entity_drawer.rs` / `effect_drawer.rs` | 实体/特效绘制 |
| `graphwar_graphics_manager.rs` | 图形资源管理 |
| `graphwar_texture_loader.rs` | 贴图加载 |

## 3. 对战流程

| 模块 | 职责（推断） |
|---|---|
| `graphwar_turn_manager.rs` | 回合推进、当前玩家 |
| `graphwar_game_state_manager.rs` | 一局的状态机 |
| `graphwar_mode_manager.rs` | 游戏模式（经典/ODE/…） |
| `graphwar_team_manager.rs` | 队伍 |
| `graphwar_player_manager.rs` / `graphwar_local_player_manager.rs` | 玩家 |
| `graphwar_soldier_manager.rs` | 士兵实体 |
| `graphwar_life_manager.rs` | 生命/死亡 |
| `graphwar_target_manager.rs` | 目标选择 |
| `graphwar_obstacle_manager.rs` | 障碍物 |
| `graphwar_level_manager.rs` / `graphwar_level_generator.rs` | 地图生成 |
| `graphwar_function_manager.rs` | 每个玩家的函数存储（原串/修正串） |

## 4. AI

| 模块 | 职责（推断） |
|---|---|
| `graphwar_computer_player_manager.rs` | 电脑玩家调度 |
| `graphwar_function_evolutionator.rs` | **函数进化**：疑似对候选表达式做变异/选择，用于 AI 找射击函数 —— 优先逆向目标 |

## 5. 联机

| 模块 | 职责（推断） |
|---|---|
| `graphwar_event.rs` (≥1154，T126 已落码) | 事件枚举（最大规模的协议定义）；74 个载荷结构体 + 2 个手写方法，逐位对拍官服 1717 帧 / 回放 103183 帧（`docs/06` §173） |
| `graphwar_remote_event_handler.rs` (≥465) | 远端事件分发 |
| `graphwar_event_handler.rs` | 本地事件处理 |
| `graphwar_game_server.rs` (≥336) | 房间内权威服务端 |
| `graphwar_game_client.rs` | 客户端 |
| `graphwar_server_broker_handler.rs` (≥94) | 房间撮合 |
| `graphwar_server_connection_handler.rs` (≥196) | 连接管理 |
| `graphwar_client_connection_handler.rs` | 客户端连接 |
| `graphwar_lan_broadcaster_v6.rs` (≥126) | 局域网广播（v6） |
| `graphwar_lan_vbox.rs` | 局域网列表 UI |
| `graphwar_backend.rs` (≥142) | 后端接入 |

## 6. 界面与外围

| 模块 | 职责（推断） |
|---|---|
| `graphwar_play_screen_control.rs` (≥561) | 对战界面逻辑 |
| `graphwar_player_screen_control.rs` | 玩家界面 |
| `graphwar_setup_control.rs` / `graphwar_lobby_control.rs` | 开局/大厅 |
| `graphwar_campaign_control.rs` | 战役模式 |
| `graphwar_replay_control.rs` / `graphwar_replay_player.rs` | 回放 |
| `graphwar_button.rs` / `graphwar_long_press_animation.rs` | UI 控件 |
| `graphwar_audio_control.rs` (≥241) | 音频 |
| `graphwar_name_manager.rs` / `graphwar_color_manager.rs` / `graphwar_rank_manager.rs` | 名称/配色/段位 |
| `graphwar_tick_handler.rs` | 每帧 tick |
| `graphwar_game_recorder.rs` | 对局录制 |
| `graphwar_video_writer.rs` | 录像导出 |
| `graphwar_crash_reporter.rs` (≥100) | 崩溃上报 |
| `graphwar_logger.rs` / `graphwar_nodes.rs` / `graphwar_module_container.rs` | 基础设施 |
| `graphwar_ad_switch.rs` / `android_iap.gdc` | **广告 / 内购**（`19-android.md`：判据只有 `are_ads_enabled() = !owned`） |
| `graphwar_backend.rs` | **联机层，不是广告**（15 个方法名：`start_server` / `start_client_to_*` / `lan_broadcaster` / `broker` / `get_next_clip_checkpoint`…，且**不是 Godot 类**）——`19-android.md` 更正 |

## 7. 第三方 crate（同名 `src/` 路径，勿混淆）

`src/parser.rs`、`src/uts46.rs`（idna）、`src/zio.rs`（flate2）、`src/time.rs`、
`src/socket.rs`、`src/types.rs` 等属于依赖库，不属于游戏本体。

## 8. 观测结果：函数 → 模块（首批）

**方法**（无 Ghidra，纯静态，2.5 分钟）：

1. 在二进制里扫 `src/<file>.rs` 字符串，算出其虚拟地址；
2. Rust 的 panic `Location` 是 `{ptr, len}` 结构体，字符串地址存在 `.data.rel.ro`
   的 `R_X86_64_RELATIVE` 重定位 addend 里 —— 于是反查"哪个指针槽指向这个字符串"；
3. 取引用该槽位的指令（capstone 建的 rip-relative 交叉引用）；
4. 用 `.eh_frame` 恢复的函数边界判定指令属于哪个函数。

产物：`fixtures/module_map.tsv`（脚本 `tools/module_map.py`）。

**观测到的规模**（游戏自身模块，按归属函数数排序）：

| 模块 | 归属函数 | 引用点 | 模块 | 归属函数 | 引用点 |
|---|---|---|---|---|---|
| `graphwar_game_client.rs` | 68 | 311 | `graphwar_plane.rs` | — | — |
| `graphwar_game_state_manager.rs` | 50 | 256 | `graphwar_function_input.rs` | — | — |
| `graphwar_level_manager.rs` | 40 | 590 | `graphwar_nodes.rs` | — | — |
| `graphwar_setup_control.rs` | 37 | 82 | `graphwar_play_screen_control.rs` | — | — |
| `graphwar_root_node.rs` | 24 | 186 | `graphwar_lan_vbox.rs` | — | — |
| `graphwar_mode_manager.rs` | 21 | 46 | `graphwar_client_connection_handler.rs` | — | — |
| `graphwar_module_container.rs` | 20 | 20 | `graphwar_level_generator.rs` | — | — |
| `graphwar_function_evolutionator.rs` | 16 | 39 | `graphwar_audio_control.rs` | — | — |

合计 **56 个游戏模块、544 个函数归属**（约占 13263 个可分析函数的 4.1%）。

> ⚠ 本表已按 §12 修正后的函数边界重算；§12 之前的旧数字（483 / 3.6%）作废。

**这个数字为什么小**：只有带 `Location` 的 panic / `unwrap` / 索引越界点才留锚。
没有 panic 点的函数（纯计算、被内联的叶子函数）不会出现在表里。

**下一步**：以这些锚点做种子，沿调用图扩散（被 A 调用的函数按 A 的模块归属），
并标注为"推断"而非"观测"。这一步能覆盖大部分剩余函数，但必然带噪声。

顺带可读出的结构信息：`graphwar_game_client.rs` 归属函数最多（72），说明联机客户端
逻辑远比"一个客户端类"要重；`level_manager` 的引用点密度最高（590 次 / 36 函数），
说明它对配置项的读取非常频繁。

## 9. 第三方 crate 的干扰

同一套方法也会命中依赖库（`time.rs`、`weak_caller.rs`、`entity_drawer.rs` 等），
它们**不是**游戏代码：文件名没有 `graphwar_` 前缀。统计时先按前缀过滤。
注意 `entity_drawer.rs` / `effect_drawer.rs` 虽不带前缀，但确实是游戏自己的绘制模块
（见 §2），这类要靠人工判断。

## 10. 调用图扩散（推断层）

以 §8 的 376 个锚点做种子，沿**直接调用边**扩散（`tools/propagate.py`）。
全库共解析出 **34326 条**直接调用边。

规则刻意保守：未标注函数要至少 2 条已标注邻居边、且同一模块占 ≥ 2/3 才被标注；
单一邻居的一律不标。

| 轮次 | 新增 | 累计 |
|---|---|---|
| 1 | 169 | 610 |
| 2 | 182 | 792 |
| 3 | 93 | 885 |

**结果：885 / 13263（6.7%），其中观测 441、推断 444。**

| 模块 | 观测 | 推断 | 合计 |
|---|---|---|---|
| `graphwar_root_node.rs` | 24 | **218** | 242 |
| `graphwar_game_client.rs` | 43 | 70 | 113 |
| `graphwar_obstacle_manager.rs` | 8 | 42 | 50 |
| `graphwar_setup_control.rs` | 37 | 9 | 46 |
| `graphwar_lan_vbox.rs` | 10 | 34 | 44 |
| `graphwar_function_evolutionator.rs` | 16 | 12 | 28 |

**必须说明的偏差**：`root_node` 从 16 暴涨到 194，不是因为它真有 194 个函数，
而是它作为主场景节点**调用几乎所有模块**——扩散法对 hub 节点天然高估。
所以 §10 的数字只能用于"排序参考"，不能当作模块规模结论；
真正的规模要靠反编译后逐个确认。

`plane` / `turn_manager` / `level_manager` 这些**没有**被高估（推断数为 0 或 1），
说明它们的调用关系比较封闭，可信度反而更高。

## 11. 逐模块反编译的入口

`fixtures/module_funcs.tsv` 给出每个模块的函数地址清单（观测层，474 条），
可直接喂给反编译器。

**地址换算**：这张表用的是 ELF 虚地址；Ghidra/REA 的地址 = 虚地址 **+ 0x100000**。
例如 `graphwar_plane.rs` 的首个函数 `0x4b1784` → REA 里是 `0x5b1784`。

`graphwar_plane.rs` 的 10 个函数（虚地址，已按 §12 的 Ghidra 边界重取）：

```
0x4b2260 0x4b23e0 0x4b5df0 0x4b7a70 0x4b83f0
0x4bc490 0x4bc6b0 0x4bc860 0x4bcab0 0x4be3e0
```

各函数的规模与已确认的语义见 [`08-plane.md`](08-plane.md)。

## 12. 函数边界的数据源修正（重要）

**本节推翻了本仓库第一版的地基。**

### 12.1 发现

上游 `analysis/build_index.py` 依赖 `funcstarts.pkl`（从 `.eh_frame` 恢复函数起点）。
用它做归属时，我注意到 Ghidra 反编译出的函数入口与它**对不上**，于是做了三项交叉检查：

| 检查 | 结果 |
|---|---|
| 旧表 13430 个起点 与 Ghidra 13503 个起点 的交集 | **只有 2 个** |
| 旧表起点处是否存在指令边界 | 否（如 `0x4b1784` 处的指令根本不存在） |
| Ghidra 起点处是否是函数序言 | 是（如 `0x4b1800` = `push r15; push r14`） |
| 旧表地址是否落在 `.text` 内 | 否，最大值 `0x969054` **超出** `.text` 末尾 `0x94eb84` |

结论：`.eh_frame` 那份解析**是坏的**，Ghidra 的边界才是真的。

### 12.2 地址换算（现在钉死了）

- `Ghidra 地址 = 虚地址 + 0x100000`
- 验证：13503 个 Ghidra 函数里 **13263** 个落在 `.text` 的换算区间
  `[0x47b940, 0xa4eb84]` 内；其余 240 个是外部/其他块。

### 12.3 影响与处置

- 之前"线性反汇编与 `.eh_frame` 有字节级漂移"的说法**因果搞反了**：
  漂移的是那份 FDE 表，不是反汇编。已在 `06-verification.md` §11 更正。
- 归属流程改为：Ghidra 函数表 →（减 `0x100000`）→ 虚地址边界 → 与 capstone
  指令地址对齐。转换结果落在 `analysis/funcstarts_ghidra_va.pkl`（13263 条）。
- §8 / §10 的数字已按新边界重算；旧数字（483 / 628）作废。

### 12.4 仍然成立的结论

模块↔字符串的**关联**不受影响（那是"字符串被谁引用"，只看 xref，不需要函数边界）。
受影响的只是"某个函数算哪个模块"的判定，因此 §8/§10 之外、
依赖具体函数地址的结论（如 §11 里的 plane 地址清单）都需要按新边界重取。

## 13. 首批逐模块反编译观测（含负结果）

> 来源：早期按模块逐篇记录的四份文档（原 `10`/`12`/`13`/`14`），2026-11 文档归并时并入本节，
> 原文件移入 `docs/archive/`。**本节只收"能指到地址"的观测与负结果**；
> 语义若后来被解出，"后续"列会给出现在的权威文档。
>
> 地址约定：除特别标注外都是**虚地址**；Ghidra/REA 地址 = 虚地址 + `0x100000`，
> **只能加一次**（踩过两次，见 `90` §2.6/§2.7）。

### 13.1 `graphwar_life_manager.rs`（原 `10`）

Ghidra 边界下 **9 个函数**，全部反编译成功：

| 虚地址 | 规模 | 备注 |
|---|---|---|
| `0x453a60` | 167 行 | |
| `0x453c60` | 93 行 | |
| `0x453de0` | 229 行 | 本模块最大 |
| `0x454020` | 48 行 | |
| `0x454120` | 204 行 | |
| `0x454420` | 194 行 | |
| `0x454790` | 84 行 | |
| `0x454950` | 167 行 | 存活判定（`&1` 为真才算活，`AI.md` §8.4） |
| `0x454b40` | 104 行 | 入口迹象 |

~~另有 3 个 33 行的极小函数（`0x554730/750/770`）不带模块锚，归属未知。~~
**✅ 已结案（2026-11，`docs/151` §2.7）**：这一簇**不是游戏代码**，是**三方 X.509/CRL 栈**
（`webpki`/`rustls` 一类）的 panic/`format_args!` 助手 —— 它们 `lea` 的全是证书词汇
（`revocation_date` / `reason_code` / `invalidity_date` / `KeyCompromise` / `CaCompromise` /
`signed_data` / `BorrowedCertRevocationList` / `next_update` @`0x1c94bc`–`0x1c971f`）。
而且 **`0x554730` / `0x554750` 根本不是函数起点**：`.eh_frame` FDE 给出这两处所属函数是
`0x5546c0..0x554762`；只有 `0x554770`（`0x554770..0x554826`）是起点。
⇒ **不进复原分母**（AGENTS §4：指不到 `graphwar_*.rs` 的一律不算原版模块）。

外部调用者（`tools/callers.py`，只覆盖直接调用）：

| 调用者（虚地址） | 次数 | 模块 |
|---|---|---|
| `0x4759f0` / `0x473520` / `0x472470` / `0x470b70` / `0x476a20` | 5 | `graphwar_game_state_manager.rs` |
| `0x4b4b60` / `0x517690` / `0x4b2890` | 3 | `graphwar_game_client.rs` |
| `0x3e2830` | 1 | `graphwar_target_manager.rs` |
| `0x463da0` | 1 | `graphwar_turn_manager.rs` |
| `0x4500c0` | 1 | `graphwar_game_server.rs`（2026-11-26 按 `panic::Location` 更正，原记 `graphwar_server_connection_handler.rs`；`docs/06` §65 / §72） |

**结构观测**：每个入口先拿一个 `RwLock`，再在锁内操作**两张表**：

```c
FUN_005554b40(lock, id, a, mode, b):
    lock(...)
    FUN_00540d40(lock->0x18, id, a);        /* 表一：无条件写 */
    if (mode == 1)
        FUN_00542330(lock->0x48, id, b);    /* 表二：仅当 mode == 1 写 */
    unlock(...)
```

`0x540d40` / `0x542330` 都是 HashMap 操作（`0x646f72616e646f6d` 是 Rust HashMap 的
SipHash XOR 常量）。当时的推断是「表一 = 存活状态、表二 = 排队死亡」——
**后续：这个推断成立**，死亡在协议上就是「计划 tick + 到期生效」两条（见 `65` §1）。

**后续**：致死规则已结案（无血量 / 友军致死 / 按弹道先后，用户实测 + 我方实现一致，`65` §0）。
仍然是未知：伤害是否有数值、`0x3c2bc0` 下游怎么接到 `life_manager`、`target_manager`
为什么也写生命表（`00-status` §3）。

### 13.2 `graphwar_function_evolutionator.rs`（原 `12`，结论已被 `AI.md` 取代）

> ⚠️ 原 `12` 的标题是"评分规则未还原"，现在**已全部还原**：参数表、权重、长度、
> 适应度、装配、变异、每代构成、两阶段评分、25 s 预算都在 [`AI.md`](13-ai.md)（唯一权威）。
> 本节只保留 `AI.md` 里没写的**模块级观测**。原文地址空间混写（vaddr 当 Ghidra 写），
> 统一口径见 `AI.md` §8.6：**评分核心 = vaddr `0x51a750` = Ghidra `0x61a750`**。

原 `12` §1 列出的 16 个函数（数值按**虚地址**读）：

```
0x41a9d0 0x41ab40 0x41b500 0x41b720 0x41b880 0x41bdf0
0x4600e0 0x4602f0 0x481140 0x481870 0x4825b0 0x482c20
0x51a750 0x51b440 0x51d080 0x51eb90
```

其中末尾四个是主体（`0x51a750` 353 行、`0x51b440` 992 行、`0x51d080` 1001 行、
`0x51eb90` 853 行）。

**两个负结果（有价值，省得重走）**：

1. 这四个主体函数里**没有任何浮点字面量**（唯一的 `1.93e25` 是 `u64` 饱和转换的边界常量）。
   ⇒ 排除了"评分权重硬编码在代码里"这一路；权重实际来自配置结构体（后由 `AI.md` §2 定性）。
2. 原 `12` §5 想让 Ghidra 把 `(long)&UINT_002c63a0`（虚地址 `0x1c63a0`，`.rodata`）
   识别成 switch 跳转表，**失败了**：`jump_tables: []`，分支清单拿不到。
   ⇒ 该跳转表至今**没有**被解成 case 列表，属未完成路径。

**调用形态**：`0x61a750` 几乎不做直接调用，分派走「跳转表 + 函数指针槽」两处；
另一个观测是它拿了开火结算 `0x3c2bc0` 的指针槽——这条后来被 `98` 证实为
"AI 把候选函数当一次真实射击跑一遍"（见 `AI.md` §4、`06` §12）。

### 13.3 `graphwar_turn_manager.rs`（原 `13`）

Ghidra 边界下 **14 个函数**，全是小函数（33～236 行）：

| 虚地址 | 行数 | 直接调用数 |
|---|---|---|
| `0x4628d0` | 236 | 4 |
| `0x4627c0` | 83 | 4 |
| `0x462c10` / `0x462ec0` | 68 / 68 | 6 / 6 |
| `0x462d20` / `0x462fe0` | 81 / 80 | 8 / 8 |
| `0x463170` | 89 | 8 |
| `0x463340` / `0x463460` | 67 / 67 | 7 / 7 |
| `0x463580` / `0x463790` | 85 / 69 | 10 / 7 |
| `0x463da0` | — | 核心：轮转发 `TurnInfo`（后由 `AI.md` §8.4 解出，见下） |
| `0x46f690` | — | 位置孤立 |

外部调用者 22 个：`game_state_manager`(5)、`target_manager`(1 处 3 次)、
`mode_manager`(3)、`play_screen_control`(1 处 2 次)、`server_connection_handler`(1 处 2 次)、
`game_client`(1)。

**负结果（省一类死路）**：这 14 个函数里**没有任何浮点字面量**（连 `1000.0` 这种毫秒换算都没有）
⇒ 回合时限、超时判定**不在代码里硬编码**，是服务端下发的数据
（与 `TurnLimitInfoEvent{turn_limit}`、`TimeModeInfoEvent{time_mode}` 一致）。

**形态**：最大的 `0x4628d0` 通篇是 `0x28` 步长的开放寻址循环，外层套 `RwLock`。
**后续**：那张 `0x28` 步长的表 = **玩家 → `{Vec<soldier_id>, index}`**
（射手轮转用，`98` §2 已从 `0x4628d0` 读死）；状态机见 `41`、报文序列见 `43`。

### 13.4 `graphwar_target_manager.rs`（原 `14`，**仍未解**）

模块共 **5 个函数**：`0x3e2830`、`0x465780`、`0x465870`、`0x465910`、`0x46f310`。

枢纽 `0x3e2830` 的直接调用者只有 4 个：

| 调用者 | 模块 | 含义 |
|---|---|---|
| `0x3d61a0` | `graphwar_tick_handler.rs` | **每帧/定时触发** |
| `0x459690` / `0x459f20` | `graphwar_client_connection_handler.rs` | 网络事件到达 |
| `0x3d7380` | `graphwar_replay_player.rs` | **回放走同一条路径** |

三条观测结论：

1. 它是**周期性更新**，不是"玩家点一下就调用一次"；
2. **回放与实时对局复用同一段逻辑**——这解释了回放为什么能精确重现对局；
3. 网络事件也驱动它。

~~`0x465780`（95 行）是典型 SIMD 字节扫描……当时的推断是"在扫 1000×600 掩膜找第一个命中像素"。~~
**❌ 这条推断已被 `15-target-life.md` §6 证伪**：`0x465780` **不是**掩膜扫描，而是
**hashbrown 集合迭代 + 逐个 id 发 `TargetInfo`**（新连接进来时补发已有目标）。
全二进制只有 2 处构造 `TargetInfo`：`0x46f3af`（造目标）与 `0x46580e`（补发）。
〔任务 83（2026-11-10）四形态复扫复核：`target_info_event` = tag 23，其 materialize 点修前修后
**都是 28 处**（`0x46580e` 是其中之一，落在 `graphwar_target_manager.rs` 的 `0x465780` 体内）；
`0x46f3af` 不是 `movabs` 形态，本次**未复核** ⇒ 本节"2 处构造"**不变**。见 `docs/07` §7.1.1。〕
当年"读不懂"正是因为它根本不是那件事。

⚠️ 同节把 `0x3e2830` 归到 `target_manager` 的依据是 panic 串启发式——而那套启发式
已被 `10-campaign.md` §12.6 判为**不可靠**（一个函数引用两个模块的 Location 会出两行）。
用行号法复核只剩 1 条，且可由内联解释 ⇒ **归属存疑**。

**为什么停在这里（诚实记录）**：这几个函数都很小（30～95 行），但反编译产物**基本不可读**——
SIMD 内联把 20 行 C 展开成 60 行位运算，`SUB161(...)`/`auVar` 满屏。再往下读要换手段
（按 16 字节向量反推原始 C，或用 `read_bytes` 看缓冲区首地址与长度）。

**若要继续**：
1. 查 `0x465780` 里缓冲区指针的来源，拿到 `(data_ptr, len)` 的实际常量
   → 能直接判定它扫的是不是 1000×600 掩膜；
2. 查 `0x3e2830` 调用点前后传了什么参数（尤其是否带 `soldier_id`）；
3. `0x28` 步长那张表已由 `98` 解出（不是"目标候选集"，原 `14` §5 的猜测**可以划掉**）。

### 13.5 一条贯穿三个模块的形态观测

`life_manager`、`turn_manager`、`function_evolutionator` 都是**同一套路子**：
`RwLock` + 若干张 HashMap，没有明显的面向对象层次。
所以这里的"模块"更像"一组围绕同一张表的小函数"，不是类。

## 14. 模块级覆盖审计：54 个模块，479 个函数连地址都没落过纸（2026-11）

### 14.1 为什么要做这个

用户反复问"所以到底漏了什么"。此前唯一的答案是 `06-verification.md` 的**模式维度**矩阵
（`TurnMode × FunctionMode × TimeMode × AxisMode`），它回答的是"我这些结论在哪个
模式下成立"，**没有回答"哪些代码我从没看过"**。§1–§7 的表全是按模块名**推断**的职责，
不是审计。

工具：`tools/module_audit.py`（输入全是已有夹具，不重新反汇编）。

### 14.2 口径，以及它为什么不能当完成度

> ⚠️ **2026-11-06 更正（`10-campaign.md` §2）**：本节的**基础数据 `fixtures/module_funcs.tsv` 不能用来判定函数身份**。
> 那张表是按 `src/<file>.rs:<line>` 的 panic 串启发式归堆的，**一个函数只要引用了两个模块的
> `panic::Location` 就会在那两个模块下各出现一行**（全表 75 个地址如此，例如 `0x466d20`
> 同时被归到 `plane_pos_manager` 和关卡相关模块）。
> ⇒ 本节的分档**只能当"某模块名下的函数里有多少被文档提过地址"的粗估**，
> **不能**据此说"这个函数属于哪个模块"，更不能据此判断"某个功能没做"。
> 真实例子：`0x466d20` 被本表归到 `graphwar_plane_pos_manager.rs`，
> 实际它是**关卡开场驱动**（`10-campaign.md` §2）。

`cited` = **函数起始地址在 `docs/**/*.md` 里被写下来过**。它测的是"我有没有把地址
落在纸面上"这个**记录习惯**。

两个方向都实测过噪声：

* **假阴性**（懂了但没写地址）：`graphwar_function_input.rs` 映射到 13 个函数，
  引用数 **0** —— 可解析器 `0x4ed670` 是**逐位验证**过的，它根本不在
  `fixtures/module_funcs.tsv` 里（该表只收"有 panic 字符串被引用"的函数）。
  `graphwar_plane_pos_manager.rs` 同理：`px = 20x + 500` 是常量反查得到的，文档里
  一个 `0x3c62xx` 都没有。
* **假阳性**（写了地址但没读懂）：只被 xref 表连带提到的地址也计数。

⇒ 所以下面这张表**只能**用来找"大面积、连地址都没出现过"的模块。`NO-CITE` 不等于
"没看过"，要下结论必须逐条人工复核。

### 14.3 分档

| 档 | 模块数 | 函数数 | 占比 |
|---|---|---|---|
| `core`（引用率 ≥ 40%） | 18 | 188 | 21.2% |
| `partial`（15%–40%） | 4 | 53 | 6.0% |
| `thin`（> 0 但 < 15%） | 4 | 165 | 18.6% |
| `NO-CITE`（一个地址都没写过） | **28** | **479** | **54.1%** |

另有全二进制口径：**13263** 个函数里，文档写下过地址的 **168** 个 = **1.27%**。
（分母混着 Rust std / hashbrown / Godot 绑定，所以这个数注定很小，
**不能**读成"只做了 1.3%"。它只能说明"绝大多数函数我连提都没提过"。）

### 14.4 28 个 `NO-CITE` 模块，按域归堆

| 域 | 模块（函数数） | 小计 | 说明 |
|---|---|---|---|
| **界面 / 呈现** | `root_node`(242)、`setup_control`(46)、`lan_vbox`(44)、`nodes`(14)、`long_press_animation`(8)、`player_screen_control`(8)、`play_screen_control`(7)、`graphics_manager`(7)、`button`(6)、`texture_loader`(1) | **383** | 客户端 agent 正在做。注意：**界面行为主要写在 `.gdc` 脚本里（105/105 已反编译），这些 Rust 函数是脚本底下那层原生调用**——所以"没引用过 Rust 地址"不等于"界面没还原" |
| **对局元信息** | `function_manager`(7)、`rank_manager`(4)、`name_manager`(3)、`local_player_manager`(3)、`event_handler`(3)、`logger`(3)、`campaign_control`(1)、`lobby_control`(1) | **25** | 真盲区。`name_manager` / `rank_manager` 对应 `07-protocol.md` 里缺的 `NameInfo`/`RankInfo` 一组事件 |
| **音频** | `audio_control`(14) | **14** | `.so` 里有完整的 WAV 解析错误串（`no WAVE tag found`、`no RIFF tag found`、`bits per sample is not 8 or 16`…），说明**音频是运行时解析 WAV 的**。与用户说的"有一个文件损坏"直接相关：坏文件会在这里被拒 |
| **广告 + 联机后端** | `ad_switch`(7)、`backend`(6) | **13** | 见 §14.5。⚠️ **`backend` 不是广告，是联机层**（`19-android.md` §3） |
| **录像 / 回放 / 视频** | `replay_control`(3)、`video_writer`(3)、`game_recorder`(2) | **8** | 我们只做了**读**回放（`tools/parse_replay.py`），没做**写**。注意还有 `publish_video_to_album` / `Android_mediastore_holder`——"把回放发到相册"是 Android 专属 |
| **联机外围** | `lan_broadcaster_v6`(4)、`server_broker_handler`(3) | **7** | 房间发现与 broker，见 `09-network.md` §7 |
| **已知假阴性** | `function_input`(22)、`plane_pos_manager`(7) | **29** | §14.2 说的两个反例 |

### 14.5 顺带确认的两件事

1. **广告 / 内购在 `.so` 里是有代码的**，不是"Linux 上不存在"这么简单：
   字符串里有 `IAP_holder`、`Ad_holder`、`purchase_pending` / `purchase_confirmed` /
   `purchase_denied`、`create_ad_view` / `destroy_ad_view`、`request_permissions_result`、
   `unlock_skins`、`purchase_graphwar_support`。
   这些是 Godot 的 **Android 单例**调用（`Android_mediastore_holder` 同类），
   ⇒ **Linux 端跑不到**（用户判断正确），但**代码路径在**，要看行为得走 APK。
2. **段位图标共 22 张**（`rank_0` … `rank_21`，观测）。⚠️ 包里**没有 `.svg`/`.ttf` 文件**——
   导出时源资源已剥离，包里只有 `.ctex`（编译后纹理）与 `.fontdata`；
   那些 `res://.../xxx.svg` 路径是 `.import/.remap` 存根里的**源路径**（`16-client.md` §4）。
   ⚠️ **本节原先由它推出的两条结论已被 `02-module-map.md` 推翻一半**：
   - "22 张图标 ⇒ 22 个段位"**不成立**：`rank_manager` 的 4 个函数里**没有任何**
     22 项表、取模或阈值比较，段位换算**不在这个模块**（可复现的负结果）。22 档位仍未知。
   - `user://campaign.save` 的引用点**不在** `0x418820`，而在 `0x418170` / `0x4183b0`
     ⇒ "那 1 个函数只做存取"的说法证据链要换：方向对，但地址指错了。
   详见 `02-module-map.md` §14。

### 14.6 这份审计没做的事

- 没区分"函数属于游戏逻辑"还是"编译器/库内联产物"——`module_funcs.tsv` 已经是
  "能归到 `graphwar_*.rs` 的"，但传播层（`module_map_propagated.tsv` 的 `inferred` 列）
  会把邻居也算进来，所以 885 这个总数是**上界估计**；
- 没评价"看懂了多少"，只评价"提没提过地址"；
- `NO-CITE` 的 28 个模块**没有逐个反编译**，§14.4 的"说明"列是据名字与同族字符串的推断。

---

## 15. 对局元信息八模块（23 函数）——原 `112-meta-managers`

> 这一节补的是 §14 里归为「对局元信息 25 个函数、`NO-CITE`」的那一堆（本文覆盖其中 23 个）。
> 全文与逐地址证据：[`archive/112-meta-managers.md`](archive/112-meta-managers.md)。

### 15.1 一页结论

1. **名字存哪**（Q1）：`HashMap<u32 /*player_id*/, String>`，
   **entry 32 字节**、key 是 u32 @entry+0、`String` @entry+0x8（cap/ptr/len = +0x8/+0x10/+0x18）。
   名字本身是 Rust `String`，**不是** Godot `GString`。〔逐位〕
2. **`NameInfo` 的字段**（Q1）：serde 原文 `struct NameInfoEvent with 2 element`。
   线上事件 `name_info_event` 的判别值 = **60（0x3c）**，payload = `String` @+8 + `u32` @+0x20。
   两处独立命中（构造处 + 反查表），见 §4。〔逐位〕
3. **`RankInfo` 的字段**（Q2）：判别值 = **67（0x43）**，**线上 2 个字段** ——
   serde 原文 `struct RankInfoEvent with 2 elements`（`.rodata` **`0x1bbda7`**，二进制自己说的），
   真实抓包里就是 `{"RankInfo":{"entity_id":229,"rank":0}}` / `{"…":232,"rank":null}` 两个键。
   **✅ 2026-11-26 结案（任务 T14）：早先记的"3 个 dword"是内存布局，不是第 3 个字段**——
   三个 dword = `entity_id`(u32) + **`Option<u32>` 的 (判别值 u32, 值 u32)**：
   广播侧 `0x454e0c mov dword [rsp+8],1`（= Some）、`0x454e19` 放 `(rank, entity_id)`；
   set 侧 `0x4550b0 cmp edx,1 / jne 0x4550c3`（判别值 ≠ 1 ⇒ 走"删条目"分支 ⇒ 线上 `rank:null`）。
   所以 **2 vs 3 的矛盾收敛为 2**，见 §5.4 与本行新证据。〔逐位（serde 串 + 抓包）+ 观测（指令）〕
4. **段位怎么算**（Q2）：**✅ 2026-11-26 改判 E 档（服务端算，客户端只搬运）**。
   `rank_manager` 里算不出来：4 个函数（`0x454d80`/`0x454e80`/`0x454f30`/`0x455090`，
   Location 全在 `src/graphwar_rank_manager.rs`）只有 `HashMap<u32,u32>` 存取 + 广播 tag 67；
   **指令计数（正对照见 `docs/06` §59.5）：67 / 36 / 91 / 70 条指令，浮点四则 + 除法/取模 = 0**，
   而对照函数 `GraphwarPlane::draw` `0x4b5df0` 的 1158 条里 `divss`×2 `mulss`×4 `subsd`×2 `mulsd`×1。
   值的来源：唯一写入口 `0x455090` 的两个调用点都在**收包侧**（`0x3e0757` in
   `src/graphwar_remote_event_handler.rs`；`0x3e2a6f` in 事件分派 `0x3e2830`），后者在调用前
   刚从**来报 payload** 读三个 dword（`0x3e2a29 [rbx+8]` / `0x3e2a2c [rbx+0xc]` / `0x3e2a30 [rbx+0x10]`）。
   `.rodata` 里段位相关数据只有 **22 条** `res://ranks/rank_0.svg` … `rank_21.svg`（`0x1c3481` 起，
   加载点 `0x4c9190` 的 22 个 `lea`）；段位名/阈值表 **0 命中**（`Bronze/Silver/Platinum/…` 整文件扫）。
   ⇒ 客户端用这个数字只当**图标下标**（0..21，22 张图）。值域 0..21 是**推断**（图标数给上界，
   代码里没看到 clamp/取模 ⇒ `rank > 21` 的行为**未知**）。〔观测（负结果+正对照）+ 逐位（负结果）〕
5. **每个士兵的函数存哪**（Q3）：`HashMap<u32 /*player_id*/, 112 字节>`，
   **entry 120（0x78）字节**，value 开头就是一个 `Vec<Token>`（元素 16 字节）。
   `Token = 16 字节` 这一条与 `AGENTS.md` 的硬事实**对得上**。〔逐位〕
6. **战役进度**（Q4）：`user://campaign.save` 确实存在（0x1bfe28），但它**不**被
   `graphwar_campaign_control.rs` 唯一那个函数（0x418820）引用，而是被 0x418170 / 0x4183b0 引用；
   这 2 个函数没有 panic 串、**无法证明**属于 `campaign_control.rs`。〔观测 + 归属未知〕
7. **副产品**：顺手把 `.rodata` 里的**事件名全表 + 判别值对应关系**解出来了（§3、§4.2）。
   `07-protocol.md` §4 说"判别值不上线、不用管"——**结论仍成立**，但它现在不再是"不可验证"了。

---

### 15.2 地址总表

`vaddr` 为 ELF 虚地址；`Ghidra = vaddr + 0x100000`。`size` 由 Ghidra 入口表给出。
`line` 来自该函数内引用的 `panic::Location`（`src/<file>.rs:LINE`），**是观测**，
不是"函数在源文件第几行开始"，但足以给出源文件内的相对次序。

#### 15.2.1 `graphwar_function_manager.rs`（7，`NO-CITE`）

| vaddr | size | line | 一句话 | 证据 |
|---|---|---|---|---|
| `0x455b60` | `0x2d0` | 165 | **取**某 player 的 token 向量（克隆 `Vec<Token>` 返回） | 观测→逐位（`shl r15,4` + `memcpy` 16N） |
| `0x455e30` | `0x7c0` | 152/153/158/161 | **设**：两个 `&str` 各喂一次解析器 `0x4ed670`，再发事件 tag 35 | 观测 |
| `0x4565f0` | `0x220` | 169 | 同类存取（与 0x455b60 的 self 骨架完全同形） | 推断 |
| `0x456810` | `0x370` | 192/199 | 按 player_id 在 `X+0x38` 的 map 上查一条并写字段 | 观测 |
| `0x456b80` | `0x270` | 181/186 | 同上，另一个字段 | 推断 |
| `0x456df0` | `0x190` | 208 | 同形，偏移 0x20/0x28/0x30/0x38/0x40/0x48 | 推断 |
| `0x456f80` | `0x190` | 213 | 与 `0x456df0` **偏移直方图完全一致**（疑似同构的另一字段/另一模式） | 推断 |

#### 15.2.2 `graphwar_name_manager.rs`（3）

| vaddr | size | line | 一句话 | 证据 |
|---|---|---|---|---|
| `0x518f10` | `0x120` | 69 | 遍历 `HashMap<u32,String>`，逐条发 `name_info_event`(60) | 逐位 |
| `0x519030` | `0x90` | 79 | **处理 `entity_removed_event`(14)**：从 map 里删掉该 player | 逐位 |
| `0x519350` | `0x100` | 57 | **设名**：`map.insert(player_id, String)` + 发 `name_info_event`(60) | 逐位 |

#### 15.2.3 `graphwar_rank_manager.rs`（4）

| vaddr | size | line | 一句话 | 证据 |
|---|---|---|---|---|
| `0x454d80` | `0x100` | 73 | 遍历 `HashMap<u32,u32>`，逐条发 `rank_info_event`(67) | 逐位 |
| `0x454e80` | `0x70` | 83 | 处理 `entity_removed_event`(14)：从 map 删 | 观测 |
| `0x454f30` | `0x160` | 33 | **初始化/订阅**：向事件处理器订阅 `new_connection_event`(20 B) 与 `entity_removed_event`(20 B) | 逐位 |
| `0x455090` | `0xd0` | 61 | **设/清**：`edx==1` → 写 `self+0x18` 的 map，否则删 `self+0x38` 的 map，然后发 (67) | 逐位 |

#### 15.2.4 `graphwar_local_player_manager.rs`（3）

| vaddr | size | line | 一句话 | 证据 |
|---|---|---|---|---|
| `0x519f40` | `0x630` | 107–128 | 处理 `player_info_event`(13)：按连接 id 过滤，push 进 `Vec<u32>`，首次入列时发 5 个"请求"事件 | 观测（tag 值逐位） |
| `0x51a570` | `0xa0` | 76/81 | 处理 tag **7**：`self+0x18:=1`、`self+0x1c:=payload.u32`、`self+0x10:=0`，并发 tag **8** | 逐位 |
| `0x51a610` | `0xe0` | 146 | 处理 `entity_removed_event`(14)；函数体只有一条 `panic_fmt` 出口 | 观测 |

#### 15.2.5 `graphwar_event_handler.rs`（2）

| vaddr | size | line | 一句话 | 证据 |
|---|---|---|---|---|
| `0x3d38f0` | `0x16b0` | 396/407/454 | **事件名 → 判别值**分派（~50 个名字，逐字节精确比较），每个名字把 `ebx` 置成判别值 | 逐位（比较常量可复算） |
| `0x3d3630` | `0x2c0` | 467 | 用**常量** key `0x800000000000004a` 去查一条 `HashMap<u64, 订阅者集合>`（entry 0x38 B） | 观测 |

#### 15.2.6 `graphwar_logger.rs`（2）

| vaddr | size | line | 一句话 | 证据 |
|---|---|---|---|---|
| `0x3b6c70` | `0xd0` | 12 | 线程局部（`thread_local!`，Location 落在 `std/thread/local.rs:428`）槽的**换值**：拿旧句柄、`dec` 强引用、`dec==0` 就 drop、再存新句柄 | 观测 |
| `0x44dd60` | `0x630` | 44 | 真正写日志的一条（大量 `0x528070` = dealloc 与 `0x45f160`/`0x461100` 格式化/落盘） | 推断 |

#### 15.2.7 `graphwar_campaign_control.rs`（1）/ `graphwar_lobby_control.rs`（1）

| vaddr | size | line | 一句话 | 证据 |
|---|---|---|---|---|
| `0x418820` | `0x2e0` | 94 | Godot 节点取值：`clone` / `init_ref()` / `upcast_ref`，随即调用 `graphwar_nodes.rs` 的节点访问器 | 观测 |
| `0x3ef990` | `0x6e0` | 28/29/30/42/47/52 | UI 装配：取 `ShowLocalButton` / `ShowGlobalButton` / `GraphwarLanVBox` 等节点并设文本/图标 | 观测 |

#### 15.2.8 三个"影子"函数（不在 8 个模块里，但离开它们读不懂本批代码）

| vaddr | 名字（本文暂定） | 为什么必须知道它 | 证据 |
|---|---|---|---|
| `0x3d3530` | **事件入队 sink** | 本批 8 个模块共 12 处 `call [0x9bac80]` 全部指向它。`tools/ptr_slots.py` 实测 **113 个使用者**，覆盖 team/life/obstacle/turn/color/mode/… 几乎所有 manager ⇒ 它是全局唯一的"发事件"出口 | 逐位（无条件拷贝 0x48 字节） |
| `0x3e6830` | **`Event` 的析构（drop glue）**——不是"事件骨架加工" | `0x3d38f0` 的每个分支在置 `ebx` 前都 `call 0x3e6830(rdi=rsp)`，收尾把手上那个 `Event` 丢掉。**真长度 `0xd5`（`0x3e6830..0x3e6905`，FDE），不是 `0x140`**：Ghidra 把隔壁 `0x3e6910` 并了进来，`archive/112` 记的"自身调 `0x3e6600`/`0x3e6370`"其实是 `0x3e6910` 的调用 | **观测**（`docs/151` §2.1：零次写回 `(%rdi)`；69 项跳表 50 项 = `pop rbx; ret`；其余臂只 `jmp *0x9ba5a0` → `dealloc` `0x528070`） |
| `0x418170` / `0x4183b0` | 存档读写 | `user://campaign.save` 的**真正**使用者 | 观测 |

---


### 15.3 顺带拿到的完整事件名清单


`.rodata` `0x1c0d84`–`0x1c14fc` 是一段**连续的** `*_info_event` 名字数组，
被 `0x4500c0`（`graphwar_game_server.rs`；2026-11-26 按 `panic::Location` 更正，原记 `graphwar_server_connection_handler.rs`，见 `docs/06` §65 / §72）在栈上逐项建出来，
再对每一项用 `cmp r15, 0x26` 循环 **38** 次。数组按**判别值递增**排列（下面 §5.4 的交叉验证）：

```
player_info_event          entity_removed_event      soldier_info_event
target_info_event          team_info_event           remove_team_event
pos_info_event             life_info_event           life_queued_death_event
game_state_info_event      function_fire_event       function_info_event
function_active_event      function_points_event     clear_obstacles_event
add_obstacle_event         destroy_obstacle_event    queue_destroy_obstacle_event
turn_info_event            effect_info_event         axis_mode_info_event
function_mode_info_event   turn_mode_info_event      time_mode_info_event
end_of_turn_info_event     game_name_info_event      skin_graphics_info_event
face_graphics_info_event   hat_graphics_info_event   entity_effect_info_event
turn_limit_info_event      turn_count_info_event     name_info_event
color_info_event           rank_info_event           lock_info_event
chat_message_event
```

每一项的 `(ptr,len)` 都是**逐条从代码里抄的**（不是从 blob 切出来的），
所以 `name_info_event` = 15 B @`0x1c14ce`、`rank_info_event` = 15 B @`0x1c14dd`、
`lock_info_event` = 15 B @`0x1c0e26` 这些长度都是确定的。

> `07-protocol.md` §3 把这一族记成 `NameInfo` / `RankInfo`（CamelCase）。
> **线上/spine 里的键是 snake_case 加 `_event` 后缀**（`name_info_event`），
> CamelCase 只是 Rust 变体名。补协议时别写错。

---


---

## 16. 12 个 Godot 扩展类清单 + 15 个「完全未知」模块的定性（2026-11）

> 本节回答两个以前只能靠猜的问题：**哪些模块真的是 Godot 类**、**那 15 个零锚点模块各干什么**。
> **地址口径**：全部是 **ELF 虚地址**；Ghidra/REA 地址 = 虚地址 **+ 0x100000**（只加一次）。
> 所有 `.rodata` 地址都可直接与 `strings -a -t x libgraphwarrust.so` 的输出对齐
> （该文件 `.rodata` 的 `Address == Offset`，这是本节能一句句核对的原因）。

### 16.1 先纠一个地基问题：`strings` 会把相邻字面量粘成一条

Rust 的字面量**不以 NUL 结尾**，`.rodata` 里首尾相接。所以
`strings` 输出 `GraphwarAdSwitchexit_player_setttarget_info_evenfunction_active_chat_message_eve`
这种"单词"其实是 **6 个以上的字面量**。

⇒ 本节引用的 `0x1cXXXX` 一律是**一条连续可打印游程的起点**，不是每个字面量的精确起点。
要精确边界只能用 `(ptr,len)`：`.data.rel.ro` 里 `R_X86_64_RELATIVE` 的 addend 是 ptr，
**槽位 +8 就是 len**（`docs/149` §1.1 用的同一套自校验）。
**精确边界本轮只对 12 个类名做了**（见 16.2），其余都是游程级证据 —— 这就是下面很多行只能标「推断」的原因。

### 16.2 结论一：全二进制只有 **12 个** GDExtension 类

`graphwarrust::<module>::<Type>` 形态的字面量（`core::any::type_name` 的输出）只出现在
**三份 12 元清单**里，内容完全一致：`0x1bfe9c`、`0x1c1854`、`0x1c1ef8`。
（三份是因为三个不同的调用点各带了一份；`strings` 里能看到的
`graphwarrust::player_showcase::PlayerShowcasegraphwarrust::entity_drawer::EntityDrawer…` 就是其中一份。）

| # | 类型 | 模块 |
|---|---|---|
| 1 | `PlayerShowcase` | `player_showcase.rs` |
| 2 | `EntityDrawer` | `entity_drawer.rs` |
| 3 | `GraphwarRootNode` | `graphwar_root_node.rs` |
| 4 | `GraphwarPlane` | `graphwar_plane.rs` |
| 5 | `AxisDrawer` | `axis_drawer.rs` |
| 6 | `GraphwarSetupControl` | `graphwar_setup_control.rs` |
| 7 | `GraphwarLongPressAnimation` | `graphwar_long_press_animation.rs` |
| 8 | `GraphwarButton` | `graphwar_button.rs` |
| 9 | `GraphwarFunctionInput` | `graphwar_function_input.rs` |
| 10 | `GraphwarAdSwitch` | `graphwar_ad_switch.rs` |
| 11 | `EffectDrawer` | `effect_drawer.rs` |
| 12 | `GraphwarLanVBox` | `graphwar_lan_vbox.rs` |

**这条结论的用处（也是反面证据的上限）**：15 个未知模块里**只有 3 个是 Godot 类**
（`button` / `lan_vbox` / `long_press_animation`），其余 12 个**不是类**，
它们是被这 12 个节点调用的**普通 Rust 结构体/模块**。
⇒ 对手写场景的还原者：不要再给 `player_manager` / `team_manager` 去"造一个节点"，
它们没有 `class_name`、没有方法表，只以函数形式存在。
**负证据的强度**：`graphwar_graphics_manager` / `graphwar_crash_reporter` / … 这些名字
在 `.rodata` 里**没有** `graphwarrust::…` 形态的字符串（全长搜索，0 命中），
但"没有类型名"**只**说明"不是以该模块名注册的类"，**不排除**它注册时用了别的类名。

### 16.3 结论二：15 个「完全未知」模块的定性表

**档位定义**（同 `AGENTS.md` §0.3）：`观测` = 能指到反汇编地址/字符串地址；
`推断` = 有依据但**未证**（同一行必须写清缺什么）；`未知` = 除模块名外没有可用证据。

| module | 职责（一句话） | 证据 | 档位 | 还缺什么 |
|---|---|---|---|---|
| `graphwar_button.rs` | 可换皮肤图标的**按钮控件**（`GraphwarButton`），商店/对战界面共用 | 类名在两份清单里（`0x1c1ef8`/`0x1bfe9c`）；短类名 `GraphwarButton` @`0x1c40c8` 游程；**4 个 panic 锚**：`:14:10`→`0x4e8f80`、`:83:1`→`0x4e1520`/`0x4e91d0`/`0x4e9380`、`:111:1`→`0x4e9730`（ELF 虚地址）；同池有 `set_button_icon`、`res://shop_button_entry.tscn`、`ButtonSkinsVbox`、`SkinBackgroundButton` | 观测 | 方法表与属性表（`classdb_register_extension_class_method/property` 的名字序列）；`:14`/`:83`/`:111` 三处的语义 |
| `graphwar_lan_vbox.rs` | **局域网房间列表** `VBoxContainer`（`GraphwarLanVBox`），带"显示本机 IP"按钮 | 类名清单同上；短类名 @`0x1c40fd`、`0x1bfcb0`；方法名 `ShowLocalButton` @`0x1bfbac` 游程；同池 `JoinButton`/`PlayerCount`/`JoinIp`/`IpLineEdit`/`ShowLocal`；`docs/149` 记 11 个 panic 锚 | 观测 | 11 个锚函数各自语义；房间条目什么时候刷新（订阅了 `function_info_event`/`tick_event` 仍需确认调用点） |
| `graphwar_long_press_animation.rs` | **长按动画控件**（`GraphwarLongPressAnimation`）：按下/抬起喂动画矩形，并代理一个 `LineEdit` 的 `input_text` / `long_press_input_text` | 类名清单同上；短类名 @`0x1c4319`、`0x1c2b6f`；**5 个 panic 锚**：`:10:10`→`0x4be530`、`:17:1`→`0x4be6e0`/`0x4d8b00`/`0x4d8e30`、`:31:1`→`0x4be6e0`、`:52:56`/`:52:86`/`:53:56`/`:53:87`→`0x4d9500`；同池 `AnimationRect`/`button_up`/`button_down`/`pressed`/`get_input_text`/`set_long_press_input_text`/`get_long_press_input_text`/`PlayerNameLineEdit`/`text_changed` | 观测 | 动画时长/曲线的常量；`:52`/`:53` 那两对 (col 56/87) 说明同一条语句里有两个 `.expect()` |
| `graphwar_computer_player_manager.rs` | **电脑玩家**：每个 bot 一个线程，名字从固定表里取 | 字符串池 @`0x1c1854` 内有 `Failed to join computer player thread.`、`failed to spawn thread`、bot 名 `Deep Thought`/`HAL`/`Skynet`/`Agent Smith`/`Deep Blue`/`Cleverbot`/`Alpha Zordon`/`Wolfram`/`ChatGPT`、以及 `bot_0`…`bot_5` | 推断 | **缺关键一步**：这些串还没有被绑到具体函数（本轮只看清了字符串池，没做 `lea`+`mov len` 的逐条配对）；线程模型（一人一线程 vs 一池）未证 |
| `graphwar_crash_reporter.rs` | 崩溃日志落盘 `user://crash_log.txt` + 上报到 collector（地址来自 CLI/全局服务器） | 字符串 `user://crash_log.txt` @`0x1c29a9` 游程；`Failed to get global server address for crash reporting.` @`0x1c2dce` 游程；CLI 选项 `CRASH_REPORT_ADDRESS`/`crash_report_address` @`0x1bdaaf` 游程（与 `BROKER_ADDRESS`/`SERVER_PORT` 同池，`docs/07` 的启动参数块）；时间格式 `%Y-%m-%d %H:%M:%S` | 推断 | **该模块 0 个 panic 锚**，全二进制却有 **8 份** `src/graphwar_crash_reporter.rs` 字面量（其它模块各 1 份，这个 8 份是未解释的异常）；8 份都没配上 `Location` 结构 ⇒ 它们是 inline `&str`，得逐条解 `lea`+`mov len` 才能钉住函数 |
| `graphwar_texture_loader.rs` | **资源路径 → 贴图**的查表/加载（皮肤/帽子/脸/段位/图标整套 `res://…svg`） | `src/graphwar_texture_loader.rs` @`0x1b29f6`，被函数 `0x4d3180`（0x3e40 B）与 `0x4c2b90` 引用；`0x4d3180` 同体还引用 `Team1Container`/`Team2Container`/`PlayerListContainer`/`GameIpLabel`/`user://local_ip.config`，并带 `src/graphwar_setup_control.rs`、`src/graphwar_game_client.rs` 的 Location ⇒ 它是**被 setup/lan 界面复用的泛型/内联体**；panic 锚 `:145:47` | 推断 | 一个函数被两个模块的内联体共用 ⇒ 归属本身有歧义；`res://hats|faces|ranks|skins/*.svg` 全表 @`0x1c2dce` 游程只能证明"在这片代码里被引用"，**没有**证明 `(名→路径)` 的映射顺序 |
| `graphwar_team_manager.rs` | **队伍**：两队各一个容器 + 队伍条目场景 | `Team1Container`/`Team2Container` @`0x1c2d0d` 游程；同池 `res://team1_entry.tscn`、`res://team2_entry.tscn`；`docs/149` 记 7 个锚 | 推断 | 7 个锚函数语义未解；两队容器是 setup 界面还是 game 界面尚未分辨（本轮它们与 `texture_loader` 出现在同一函数体里） |
| `graphwar_player_manager.rs` | **玩家条目**的增删（玩家列表里移除玩家） | `RemovePlayerButton` @`0x1c2dce` 游程；同池 `PlayerListContainer`、`PlayerNameLabel`、`force_title_update`、`on_visibility_change` | 推断 | 3 个锚函数语义；"移除玩家"到底是 UI 还是管理器自身行为未证 |
| `graphwar_soldier_manager.rs` | **士兵条目/移除**（每名士兵一个图标格） | `RemoveSoldierButton` @`0x1c2dce` 游程；同池 `SoldierIconContainer`、`HatIcon`、`EmptyIcon` | 推断 | 4 个锚函数语义；士兵图标格是否由 `player_showcase` 而非本模块绘制，未证 |
| `graphwar_player_screen_control.rs` | **玩家界面控制器**：等级标题、改名、皮肤/帽子/脸的选择 | `PlayerScreenLevelTitleLabel` @`0x1bdaaf` 游程，同池 `Replay`/`Lobby`/`JoinIpPopUp`/`AddBotPopUp`/`ConfirmPlay`/`ExitPopUp`/`JoinLevelPopUp`（= 该屏弹出的全部弹窗名）；`unlock_skins`/`purchase_graphwar_support` 同池 | 推断 | 8 个锚函数语义；`client/` 里同名 GDScript 是**仿制品**，不能当证据（`AGENTS.md` §0.4） |
| `graphwar_effect_manager.rs` | — | 仅 `docs/149` 记 1 个 panic 锚；全仓库无字符串线索 | 未知 | 缺最小证据：那 1 个锚函数的地址 + 它引用的字符串。**这一条本轮没跑出来**（工具在工作目录被清空后只来得及重建字符串面） |
| `graphwar_entity_effect_manager.rs` | — | 仅 3 个 panic 锚（`docs/149`） | 未知 | 同上：3 个锚函数地址/字符串 |
| `graphwar_game_recorder.rs` | — | 仅 2 个 panic 锚（`docs/149`）；`docs/02` 旧行写"对局录制"是**按名字猜的**，没有证据 | 未知 | 同上；另需确认它是否与 `graphwar_replay_player.rs` 共用录像格式 |
| `graphwar_graphics_manager.rs` | — | 仅 6 个 panic 锚（`docs/149`）；旧行"图形资源管理"是**按名字猜的** | 未知 | 同上；并需分辨它与 `texture_loader` 的分工（谁持有资源表、谁只做加载） |
| `graphwar_video_writer.rs` | — | 仅 3 个 panic 锚（`docs/149`）；旧行"录像导出"是**按名字猜的** | 未知 | 同上；另需确认它是写 mp4/png 序列还是仅转发 Godot 的 `MovieWriter` |

**统计**：15 个里 **3 个 `观测`**（button / lan_vbox / long_press_animation）、
**7 个 `推断`**（computer_player_manager / crash_reporter / texture_loader / team_manager /
player_manager / soldier_manager / player_screen_control）、
**5 个 `未知`**（effect_manager / entity_effect_manager / game_recorder / graphics_manager / video_writer）。

### 16.4 这批结论怎么复核（不依赖本节，任何人可重跑）

```bash
# 1) 类清单（12 个）：三份 12 元清单都在 .rodata，rodata 的 Address == Offset
strings -a -t x libgraphwarrust.so | grep -o 'graphwarrust::[a-z_]*::[A-Za-z]*' | sort -u

# 2) 某个串是否真的属于某模块的代码：先取串地址，再找引用它的函数
#    （lea rXX,[rip±disp] 的 disp 是「到指令末尾」的偏移；写成 +disp 会算错）
#    本轮用的判据：panic::Location 的 (file.ptr,file.len,line,col) 四元组，
#    以及「同一函数体里还 lea 了哪些 .rodata 串」

# 3) 别用 fixtures/module_funcs.tsv 判函数身份：那是 panic 串的启发式，不是归属
```

**本节的可复跑脚本**：`tools/class_probe.py`
（`classes` / `module <mod>` / `func <ELF 虚地址>` / `literals <正则>`）。
它把 §16.4 的三步做成自动的：`.rela.dyn` 解 `(ptr,len)` + capstone 解 `lea`+`mov len`，
不依赖 Ghidra，秒级。`module graphwar_texture_loader` 能直接复现 16.3 里那一行的全部证据。

**本节的已知偏差（写结论时必须带上）**：
① 除 12 个类名外，字符串边界的精确长度没解，所以"同池"≠"同一模块"；
② `call rel32` 看不到间接调用，凡写"没有调用者"的地方都要配 `tools/ptr_slots.py`；
③ 一个 `Location` 结构体被多个函数引用时（`texture_loader` 就是），归属**天然有歧义**，
本节对此只写"复用"，不写"属于"。
## 17. 我们的 `src/` ↔ 原版模块（文件级对照）

> 为什么要有这一节：`src/` 原来用的是**我们自己的架构名**（`game.rs` / `api.rs` / `shot.rs`…），
> 而原版是 **82 个模块 = `scope=graphwar` 66 + `scope=other` 16**（`docs/coverage-matrix.tsv` 的
> `scope` 列，`tools/coverage_matrix.py` 生成、`--check` 通过）。文件名言不达意，读者就得自己猜
> 对应关系。本节把对应关系写成表，并把能定为 1:1 的**用原版名重命名**（`git mv`，历史可 `--follow`）。

> 📌 **口径（现值的唯一算法，别再抄旧读数）**
> ```bash
> awk -F'\t' '$2=="graphwar"' docs/coverage-matrix.tsv | wc -l   # 66 个 graphwar 作用域模块
> awk -F'\t' '$2=="other"'    docs/coverage-matrix.tsv | wc -l   # 16 个 scope=other 模块
> ls src/graphwar_*.rs | wc -l                                   # 65 个同名文件（扁平，不含子目录）
> ```
> **66 = 65 个有同名文件的模块 + 1 个没有同名文件的模块**（`graphwar_id_maker.rs` **我方还没建文件**，见下面的 T112 更正块）。
> ⚠️ **2026-11-29 T126 更正**：此前这里写"`graphwar_event.rs` 内容在 `src/events.rs`" —— **已过期**：
> T126 已建独立文件 `src/graphwar_event.rs`（74 个载荷结构体 + `serialize`/`deserialize` 两个手写方法，
> 逐位对拍官服 1717 帧 + 回放 103183 帧全部逐字节相同），并在 `src/lib.rs` 注册进 crate。
> 65 个文件 = 64 个 graphwar 作用域模块的同名文件 + `src/graphwar_event.rs`（该模块的分文件，见 `docs/06` §157.6）。
>
> 🟥 **2026-11-28 大改（T112 / 模块分母 78 → 82）：上面这套口径的"模块清单"来源换了。**
> 旧清单是**从 `panic::Location` 反推**的 —— 于是 `.so` 里 `src/<模块>.rs` 字面量出现 **0 次**的模块
> **连一行都不会有**（实测有 **11 个**这样的模块），分母被系统性漏算。现在改为**从未 strip 的
> Android 2.0.60 `.symtab` 的符号路径**读（与逆向目标同版本），模块名 = 路径第 2 段：
> ```bash
> python3 tools/coverage_matrix.py --modules   # 写 fixtures/module_denom_audit.tsv + 打印 8 条正负对照
> ```
> 本轮因此**补 4 处**（依据与对照全部写在 `docs/06` §157 与 `fixtures/module_denom_plan.txt`）：
>
> | 模块 | 处理 | 我方状态 |
> |---|---|---|
> | `graphwar_ban_list.rs` | 补行（旧清单里**整模块没有**） | **已实现**（T109 落码，`观测`） |
> | `graphwar_version.rs` | 补行（同上） | **已实现**（T109 落码，`观测`） |
> | `graphwar_id_maker.rs` | 补行（同上；Android 只剩 1 个 `LOCAL OBJECT`） | **未做**（无 `src/` 文件） |
> | `time_probe.rs` | 补行（非前缀，`scope=other`） | **未做**（0 函数 / 0 方法） |
> | `graphwar_texture_loader.rs` | **改 scope**：`other` → `graphwar`（带前缀，旧表分类错） | `观测` |
>
> ⇒ **分母 78 = 62 + 16 修成 82 = 66 + 16**；**模块级完成度从 100 % 变成 80/82 = 97.6 %**（分母变大导致的
> 下降，其中 2 个新增模块是**早就做完的**、2 个是真没做）。`docs/06` §157 有完整依据。
> ⚠ **2026-11-26 起读数变过（T30 / `task-27`）**：原来"4 个没有同名文件"（`graphwar_event.rs` /
> `graphwar_event_handler.rs` / `graphwar_remote_event_handler.rs` / `graphwar_server_connection_handler.rs`），
> 后三个已按 `panic::Location` 各建同名文件（`fixtures/boundary_audit.tsv` 的 10 条 `mismatch` 清零，`docs/06` §80）。

> 📌 **T45（2026-11-26）补的两条 `ours_file` 说明**（`docs/06` §95）：
> * `src/graphwar_server_connection_handler.rs` 的 6 个可归属函数（`0x45a560` `forward_event` / `0x45a6b0`
>   `handle_clear_bans_request_event` / `0x45a7b0` `handle_connection_removed_event` / `0x45aab0`
>   `forward_connection_specific_event` / `0x45ad30` `handle_ban_connection_request_event` / `0x45b020` `tick`）
>   **本文件内都有函数体了**（此前只有地址登记）；网络 I/O 与 Godot 动作走接缝，不在本文件复制。
> * `src/graphwar_player_screen_control.rs` 的 8 个可归属函数同理全部落码；该文件现在依赖
>   `src/graphwar_player_config.rs`（原版 `+0x00` 就是 `Rc<RefCell<GraphwarPlayerConfig>>`），
>   所以 `tests/graphwar_player_screen_control.rs` 这个独立 crate 也 `#[path]` 引了它。
> **过期的旧读数：**「58 个 `graphwar_*.rs` + 12 个非 `graphwar_` 模块」（那是按文件名前缀数的旧口径，
> 既漏了 5 个后来定性的模块，又把 `graphwar_texture_loader.rs` 算进了 graphwar）；总账一律以
> [`149-coverage-matrix.md`](149-coverage-matrix.md)（生成物）为准。

> ⚠️ **本节所有模块名原来都是从 `.rodata` 残留串反推的**（2026-11-28 T112 起**模块清单**改由未 strip 的
> Android 2.0.60 `.symtab` 符号路径定，见上面的 🟥 块；下面这段是名字来源的历史记录，仍然有效）。
> 2026-11 拿到了 **2024-07-30 版未 strip 的符号表**，从中读出 78 个模块、165 个类型、290 个方法名，
> 并解出本节「未知」档 22 个模块里的 21 个真身。**名字以 [`§18`](#18-权威名字清单2024-07-30-版未-strip-的符号表2026-11) 为准**；
> 本节 §17.1/§17.2/§17.4 里有 5 处归属被 §18.7 更正（`weak_caller` / `graphwar_crash_reporter` /
> `GameInfo` / `FunctionRandomizer` / `graphwar_replay_player`），本节的表**暂时保留原样**以免与其他分支冲突。

**这张表只回答"哪个文件对哪个模块"，不回答"还原到什么程度"**——证据档位（逐位/观测/推断/未知）
仍以 [`149-coverage-matrix.md`](149-coverage-matrix.md) 与各专题文档为准。

数据来源（只许用这三个）：

1. **模块清单**：`docs/coverage-matrix.tsv`（`tools/coverage_matrix.py` 生成）。
   下面第一列括号里的数字是 `原版可归属函数数 / panic 锚点数`（即该表的 `orig_funcs` / `anchors`）。
2. **模块职责**：本文 §1–§16（尤其 §16.2 的 12 个 GDExtension 类）。
3. **函数 → 源文件的行号锚**：`tools/class_probe.py module <名字>`（`.rela.dyn` 解 `(ptr,len)` + capstone 解 `lea`），
   以及 `.so` 里 `src/<file>.rs:LINE` 字面量。凡本表写"锚点"，都是这个工具的**观测**输出。

**状态词表**（结构状态，不是证据档位）：

| 状态 | 含义 |
|---|---|
| `一一对应` | 该原版模块的内容只落在一个（或一组同名目录下的）我方文件里，且**没有**别的东西混进来 |
| `一一对应（部分）` | 结构上 1:1，但我方只覆盖了该模块的**一部分**函数（覆盖面写在「依据」列） |
| `一一对应（⚠待核实）` | 同上，但"这个文件就是这个模块"目前只有模块名/旧文档支持，锚点**不支持** |
| `混装（待拆）` | 我方一个文件里混了**多个**原版模块的内容，边界尚无证据 ⇒ 按 `AGENTS.md` 铁律 2 保持原样并登记（§17.4） |
| `未实现` | 该原版模块在我方 `src/` 里没有实现 |
| `逐位` / `观测` | **证据档位**，不是结构状态 —— 2026-11-26 起 §17.1 末段 33 行与 §17.2 的 10 行按 `docs/coverage-matrix.tsv` 的 `status` 列填这两个词（四档定义见 `AGENTS.md` §3）。该组的「我们的文件」列（`—`）与「依据」列仍是落码前的旧原文，见 §17.1 的 🟢 横幅、§17.2 表后说明与 `docs/06` §72 |
| `我方自造（无原版对应）` | 我们自己的桥接/工具，**不许**挂原版名 ⇒ 已收进 `src/_scaffold/`（§17.3） |

**地址口径**：本表所有 `0x……` 都是 **ELF 虚地址**；Ghidra/REA 地址 = 虚地址 + `0x100000`（只加一次）。

每个表里的行**按状态分组**（`一一对应` → `混装（待拆）` → 末段那批原标 `未实现` 的行；**2026-11-26 起
那一批的状态词换成了证据档位 `观测` / `逐位`**，见下面 🔴 块与 §17.1 里的 🟢 块），组内按模块名排序。

> 🔴 **审计 2026-11-08：§17.1 最后一组「`未实现`」（44 行）与 §17.2 里的「`未实现`」行已经整体过期，
> 别当进度读。**
> 它们写的是 `src/` 大规模改名/落码**之前**的状态（那时不少界面向的文件还挂在 `game.rs` / `shot.rs` 这类自造名下）。
> 现在 **这 44 个模块 + §17.2 的 15 个模块在 `src/` 里全部有同名文件**（本轮逐个 `test -f` 验证，59/59 存在：
> `graphwar_campaign_control.rs` / `graphwar_color_manager.rs` / `graphwar_audio_control.rs` /
> `graphwar_graphics_manager.rs` / `graphwar_draw_util.rs` … 全部存在），
> 且 `python3 tools/coverage_matrix.py --check` 的总账是 **527 / 527 已实现、未做 0、未知模块 0**。
> ⇒ **进度一律以 [`149-coverage-matrix.md`](149-coverage-matrix.md) 为准**；那一组的「`未实现`」标签
> 只是**历史**（保留原样是为了不丢"当时判断"的轨迹，也是 `AGENTS.md` §0.6 说的
> "把已做完的写成没做"那类虚报的样本）。
> 每一行的**依据列**（锚点 / 文档 / 已解出的判据）仍然有效，仍可当该模块的入口读。

### 17.1 `scope=graphwar` 的 66 个模块（我方 `src/` 顶层 65 个 `graphwar_*.rs`）

> 本节**按原版模块列**（= 矩阵里 66 个 `scope=graphwar` 模块，一行一个），不按文件列：
> 2 个模块没有同名文件（`graphwar_event.rs` 内容在 `src/events.rs`；`graphwar_id_maker.rs` 我方无文件），
> 所以「表里的模块数 ≠ 文件数」（66 个模块 vs 65 个文件 = 64 个同名 + `src/graphwar_event.rs` 这个分文件）。
> `graphwar_texture_loader.rs` 带 `graphwar_` 前缀 ⇒ T112 起归回本节（旧版它在 §17.2）。
> 逐行核对（差集必须为空）：
> ```bash
> awk -F'\t' '$2=="graphwar"{print $1}' docs/coverage-matrix.tsv | sort > /tmp/m.txt
> sed -n '/^### 17.1/,/^### 17.2/p' docs/02-module-map.md | grep -o '^| `graphwar_[a-z0-9_]*\.rs`（' \
>   | sed 's/^| `//; s/`（.*//' | sort > /tmp/d.txt
> comm -3 /tmp/m.txt /tmp/d.txt
> ```

| 原版模块（函数/锚点） | 我们的文件 | 依据（锚点 / 函数名 / 文档） | 状态 |
|---|---|---|---|
| `graphwar_turn_manager.rs`（14/45） | `src/graphwar_turn_manager.rs` | 锚点 14 个（0x463790 订阅 new/entity_removed、0x4638f0、0x463da0 轮转体、0x465620、0x465780、0x470eb0…）；[`docs/archive/98`](archive/98-shooter-selection.md)（Vec<soldier_id>+游标）、[`docs/archive/117`](archive/117-server-wiring.md)（真实 TCP 上的射手轮转断言）、`docs/14-turn.md` §9。原文件 `turn.rs` | `一一对应` |
| `graphwar_function_evolutionator.rs`（16/25） | `src/graphwar_function_evolutionator.rs` | 锚点 16 个（0x41b880/0x41c360/0x41c720 抽样与装配、0x4825b0/0x482c20/0x4839e0 带 `mid > len`/`VAR_XVAR_Y` 的 token 操作）；[`docs/archive/71`](archive/ai/71-token-weights.md)（权重表 `random % 85`、常数 `N(0,1)×10.2`）、[`docs/archive/74`](archive/ai/74-fitness-formula-corrected.md)（适应度）、`docs/147`（两阶段评分与预算）、40 万次运行时抽样。原文件 `aigen.rs`。⚠ 含我方接线层 `SoldierEvolver`（见 §17.4） | `一一对应` |
| `graphwar_play_screen_control.rs`（10/64） | `src/graphwar_play_screen_control.rs` | 锚点 10 个（0x3da130、0x3dee00…，`docs/02 §11` 同款口径）；`docs/14-turn.md` §9 逐函数规格；[`docs/archive/135`](archive/135-fire-fx.md)（开火特效）。原文件 `play_control.rs`。⚠ 旧矩阵（`docs/149`）把它记成 `未做`，与本文件头和 `src/lib.rs` 冲突 —— 本轮按代码更正 | `一一对应` |
| `graphwar_life_manager.rs`（9/12） | `src/graphwar_life_manager.rs` | 锚点 9 个（0x454b40…0x455b60，`docs/02 §13.1` 那张独立表逐个相同；0x454950 是 `&1` 存活判定）；[`docs/archive/65`](archive/65-life-rules-confirmed.md)（穿过即死/友军致死，真实对局与回放逐个相同）。原文件 `life.rs` | `一一对应` |
| `graphwar_path_calculator.rs`（1/9） | `src/graphwar_path_calculator.rs` | 采样器 `0x3c2530`（`docs/04`）+ [`docs/archive/91`](archive/91-bisection-loop.md)（补 `hi = mid2` 后 24/24 用例整条点序列逐位相等）。⚠ 采样器本体**没有** panic 锚（**§20 复核结论不变**：`0x3c2530` 1,680 B 全函数体 0 个 Location 引用）；但「本模块只归属到 1 个辅助函数（0x469630/0x4696d0）」已被 **§20 更正**——本模块自己的 9 个 Location 锚**全部**落在 **`0x467530`**（= `calculate_paths`，5,408 B），`0x469630`/`0x4696d0` 只是 160 B 的 panic/drop 胶水。⇒ 「采样器 `0x3c2530` 属于本模块」仍是文档级归属，**不是**锚点归属（§20.5 / §20.7 第 2 条）。原文件 `path.rs` | `一一对应` |
| `graphwar_replay_player.rs`（5/18） | `src/graphwar_replay_player.rs` | 锚点 5 个（0x3d6d70、0x3d7380、0x3d76f0 写 `user://replays/`）；[`docs/archive/133`](archive/133-replay-player.md) §2（gzip+JSONL 格式）、[`docs/archive/136`](archive/136-replay-diff.md)/[`142`](archive/142-diff-converge.md)（400 份回放消息级对拍，71 份完全一致）。原文件 `replay.rs`。⚠ 文件内 `ReplayPlayer`（播放时钟）是我方自定模型，见 §17.4 | `一一对应` |
| `graphwar_tick_handler.rs`（2/3） | `src/graphwar_tick_handler.rs` | [`docs/archive/35`](archive/35-tick-clock.md)（113 个 `TickReply` 样本逐字节）+ [`docs/archive/42`](archive/42-end-of-turn.md)（TimeMode → 回合时长）。原文件 `tick.rs`。⚠ **待核实**：本模块的锚函数是 0x51a610 / 0x51a750 / 0x3d76f0（后两个与回放写盘同址、`contested` 与 replay_player 共有），与本文件实现的"60Hz tick 时钟 + 时长表"**没有函数级对应**；现在的对应来自矩阵旧行与模块名，属**推断**。**2026-11 复核（`tools/addr_probe.py locs`，`docs/151` 第 27 条）⇒ 核实失败**：`0x51a750`（`0xcf0` B）体内 5 条 `panic::Location` 全指 `src/graphwar_function_evolutionator.rs`（⇒ 它是**进化器**的函数，不可能是 tick_handler）；`0x51a610`（`0xd6` B）只有 1 条且指 `src/graphwar_local_player_manager.rs`；`0x3d76f0`（`0x254` B）**零** Location。三个锚都撑不住本行，函数级定位要重找 | `⚠核实失败（锚不属本模块）` |
| `graphwar_level_generator.rs`（4/26） | `src/graphwar_level_generator.rs` + `src/graphwar_level_generator/tables.rs` | 锚点 26 个（0x466d20/0x467530 等）；[`docs/archive/55`](archive/55-level-generator-closed.md)/[`56`](archive/56-levelgen-replay-complete.md)/[`61`](archive/61-levelgen-rust.md)（障碍 x/y/r 的 `to_bits()` 13/13 逐位）、[`docs/archive/103`](archive/103-disk-levelgen.md)/[`126`](archive/126-level-obstacles.md)（种子语义）。原文件 `levelgen.rs` + `levelgen_tables.rs`（ziggurat 表）——**同一个原版文件，我方按"逻辑 / 常量表"拆成两份**，主文件用原版名，表放同名目录 | `一一对应` |
| `graphwar_shot_calculator.rs`（1/12） | `src/graphwar_shot_calculator.rs` + `src/graphwar_shot_calculator/settle.rs` | 锚点 12 个（0x3c5f70 修正常数、0x3c62b0 等）；`docs/05`（修正 `c = y0 − f(±x0)`）、[`docs/archive/86 §14`](archive/86-simultaneous-turns.md)（82 发并集 152/152）、[`docs/archive/122`](archive/122-self-hit.md)（按 id 排除射手）。原文件 `shot.rs` + `settle.rs`——**同一个原版文件**（0x3c2bc0 主函数 + 0x3c5f70 修正），我方按主题拆两份。⚠ **本节原写「`0x3c2bc0` 本体没有 panic 锚」，该条已被 §20 证否**：它有 **13 个 `src/*.rs` 锚**（12 个 `graphwar_shot_calculator.rs` + 1 个 `graphwar_obstacle_manager.rs`），其中 **11 个双向唯一**⇒ 本函数已由锚点定名为 `GraphwarShotCalculator::calculate_shot_results`（`观测`，§20.5）；"settle 属于本模块"不再只靠 [`docs/archive/86`](archive/86-simultaneous-turns.md) 的行为证据 | `一一对应` |
| `graphwar_event.rs`（0/0） | `src/events.rs` | `enum Event` **74** 个具名变体（**审计 2026-11-08**：原记 72；`docs/07` §5.1 已用 arm64 跳转表把 74 格全部具名）。⚠ 本模块**零锚点**（纯数据），对应关系靠职责与 [`docs/archive/114`](archive/114-event-tags.md)。**2026-11-26（T30 / `task-27`）**同文件里 event_handler 那一半（名字表 + 查表端 + 计数值）已按 `panic::Location` 搬进 `src/graphwar_event_handler.rs`；现在只剩 `enum Event`/`ALL_VARIANTS`/`VARIANT_COUNT`/`Event::wire_tag` 与 **`GameInfo`**（原版属 `graphwar_game_info.rs`，serde impl 全路径 `docs/16` §30.9，**没搬** ⇒ §17.4） | `混装（仅剩 GameInfo，待拆）` |
| `graphwar_event_handler.rs`（2/4） | `src/graphwar_event_handler.rs` | **2026-11-26（T30 / `task-27`）已建同名文件**：`0x3d3630` `process_events`（Location `:467`）与 `0x3d38f0` `subscribe_to_event`（`:396 :407 :454`）两条 `mismatch` 的 `loc_main_file` 就是它。落码的是 `subscribe_to_event` 那一半：`DISPATCH_NAME_TAGS` + `Event::from_dispatch_name` + `NAMED_VARIANT_COUNT`（从 `0x3d38f0` 逐字节解出的"事件名 → 判别值"，[`docs/archive/114`](archive/114-event-tags.md) §3）；`events.rs` 用 `pub use` 保老路径。⚠ `0x3d3630`（用常量 key 订阅 `HashMap<u64,_>`）仍**无独立函数体**（泵在 `_scaffold/root_wiring.rs`，那是自造桥接） | `一一对应（文件名；process_events 未落码）` |
| `graphwar_remote_event_handler.rs`（3/171） | `src/graphwar_remote_event_handler.rs` | **2026-11-26（T30 / `task-27`）已建同名文件**：`0x3dee00` `handle_client_remote_event`（Location `:143` 起，**80** 锚）与 `0x3e5910` `is_leader`（`:135 :136`）两条 `mismatch` 的 `loc_main_file` 就是它。文件里装的是**证据行**（`MODULE`/`SOURCE_FILE`/2 条 `Func` + `is_leader` 的指令级观测），**0 个函数体** —— 本模块 171 锚是全二进制第三密，行为仍未实现；台账 `match` 只表示文件名对上（`docs/06` §74.3 口径） | `一一对应（仅位置；行为未落码）` |
| `graphwar_game_state_manager.rs`（33/207） | `src/game.rs` + `src/turnstate.rs` + `src/graphwar_game_state_manager.rs` | [`docs/archive/41`](archive/41-turn-state-machine.md)（6 状态 7 事件、13 次迁移在真实对局里逐个相同）、`docs/150`（胜负判定）。三份我方文件都属本模块：前两份是**运行实体 / 迁移表**，第三份是**事件层**（`SUBSCRIBED_EVENTS[7]` + `GsmEvents`，`docs/161` §2.4）；但 `game.rs` 还含 function_manager 的内容 → 见 §17.4 | `混装（待拆）` |
| `graphwar_function_manager.rs`（7/12） | `src/game.rs` + `src/graphwar_function_manager.rs` | `SoldierFunctions`（`HashMap<u32, 112 字节>`、entry 120、value 开头 `Vec<Token>`）逐条读自 [`docs/archive/112`](archive/112-meta-managers.md) §0/§2.1；7 个锚函数在 0x455b60…0x456f80。⚠ 行为与 game_state_manager 混在 `game.rs`；`graphwar_function_manager.rs` 只放 **32 B 布局**（`size_of`/`offset_of` 编译期断言，文件头自述）⇒ 见 §17.4 | `混装（待拆）` |
| `graphwar_game_server.rs`（3/86） | `src/graphwar_game_server.rs` + `src/server.rs` | [`docs/archive/43`](archive/43-turn-message-sequence.md)/[`46`](archive/46-full-turn.md)（一回合 12 条报文与抓包逐字节）、[`docs/archive/62`](archive/62-server-loop.md)（真实 TCP 跑到 EndingGame）、[`docs/archive/117`](archive/117-server-wiring.md)（回合推进接线）。原文件 `serverloop.rs`（主循环）+ `server.rs`（首包同步，与 server_connection_handler 共有） | `混装（待拆）` |
| `graphwar_server_connection_handler.rs`（6/24） | `src/graphwar_server_connection_handler.rs` | **2026-11-26（T30 / `task-27`）已建同名文件**：`0x45a560`/`0x45a6b0`/`0x45a7b0`/`0x45aab0`/`0x45ad30`/`0x45b020` 六条 `mismatch` 的 `loc_main_file` 全是它。新连接 7 条状态同步（`RoomState`/`on_new_connection`/`to_wire`，[`docs/archive/33`](archive/33-server-handshake.md) 逐字节）已搬入；`server.rs` 只剩 `on_tick_request` 薄封装 + 一条 `pub use` 再导出。⚠ 那 6 个**有锚函数**的函数体仍未落码；`0x4500c0` 按 Location 归 `graphwar_game_server.rs`（`docs/06` §65/§72），不属本模块 | `一一对应（文件名；6 个函数体未落码）` |
| `graphwar_plane.rs`（10/19） | `src/graphwar_plane.rs` + `src/plane.rs` | 像素变换 `px = x*1000/50 + 500` 来自 `0x4be3e0`，函数体在 `src/graphwar_plane.rs`（`plane.rs` 头部自述「已搬走……本文件保留 `pub use` 再导出」）；`docs/08`、[`docs/archive/39`](archive/39-punch-hole.md)（掩膜光栅化与 `is_occupied` 逐字节 / 300 随机点一致）在 `plane.rs`。⚠ `plane.rs` 还含 obstacle_manager 的掩膜 → §17.4 | `混装（待拆）` |
| `graphwar_plane_pos_manager.rs`（6/9） | `src/plane.rs` + `src/graphwar_plane_pos_manager.rs` | [`docs/archive/140`](archive/140-plane-visual.md)：`px = 20x + 500` 由常量反查得出（换算在 `plane.rs`）；`src/graphwar_plane_pos_manager.rs` 是 **24 B 布局 + `PosInfo` 两方向**（文件头：三份构建交叉验证）。⚠ 本模块的锚函数在 `0x3c7330…0x3c7cb0`（与 path_calculator / shot_calculator 同区段），与 `plane.rs` 里那条换算**没有**做过函数级对齐 ⇒ "plane.rs 属于本模块"是**推断**。**2026-11 复核（`docs/151` 第 28 条）**：`0x3c7330` 只有 `0x2f`（47）字节、`0x3c7cb0` 是 `0x8d9` B，**两者都零 `panic::Location`** ⇒ 函数级对齐仍然做不到，缺的是非锚证据（结构/体量/常量指纹） | `混装（待拆，锚无效）` |
| `graphwar_obstacle_manager.rs`（8/10） | `src/plane.rs`（掩膜）+ `src/graphwar_obstacle_manager.rs`（80 B 布局） | **2026-11-07 更正（`docs/16` §24.4 第 1/1b 行）**：本模块的锚函数是 **10 个** —— `0x3c2bc0 0x3ee190 0x3f11e0 0x3f15b0 0x3f17a0 0x3f19a0 0x3f1b30 0x3f1d30 0x3f20f0 0x3f2360`（= `fixtures/module_funcs.tsv` 本模块 10 行）。旧文那 4 个（`0x3c64c0/0x3f00b0/0x3f2480/0x3f27d0`）是 `class_probe` v1 的 `+0x1000` 平移 artifact。**旧「两处证据冲突」可结案**：`0x4f15b0` 是 Ghidra 口径，其 ELF 虚地址 `0x3f15b0` **就是**本模块锚函数之一；所谓冲突是地址空间混用 + v1 平移共同造成的。`docs/08`、[`docs/archive/39`](archive/39-punch-hole.md) 覆盖的光栅化 / `is_occupied`（摧毁 = 挖 r=0.5 洞）不变。障碍的生成与生命周期仍未落码 | `混装（待拆）` |
> 🟢 **日期更正 2026-11-26（T22 / `task-19`）：本组原标 `未实现` 的 33 行已全部过期。**
> 按 `tools/coverage_matrix.py` 重算的总账是 **527/527 已实现、未做 0、未知模块 0**（逐位 89 / 观测 438），
> 这一段里原标 `未实现` 的 33 行，状态词已逐行改成该表的实测值（`观测`；四档定义见 `AGENTS.md` §3，进度口径以 `docs/149` 为准）。
> 改的**只有状态词**：「我们的文件」列的 `—` 与「依据」列里「未落码 / 无实现 / 除模块名外没有任何观测」
> 这类描述**仍是落码之前的旧原文**（依据列是别人的证据，本轮不动）；现状请看 `docs/coverage-matrix.tsv`
> 的 `ours_file` / `ours_funcs` 列，或按 §17.5 第 1 条逐行 `test -f`。
> 另：上面 🔴 审计块（2026-11-08）写的「44 行」是那时的 §17.1 34 + §17.2 10；现在 §17.1 是 **33 行**
> （`graphwar_texture_loader.rs` 按矩阵属 `scope=other`，只在 §17.2 出现），§17.2 另有 10 行同批过期，见该表后说明。

| 原版模块（函数/锚点） | 我们的文件 | 依据（锚点 / 函数名 / 文档） | 状态 |
|---|---|---|---|
| `graphwar_ad_switch.rs`（6/3） | — | `docs/19`/[`docs/archive/132`](archive/132-android-build.md)：判据只有 `are_ads_enabled() = !owned`；AdMob 在 `.gdc` 插件侧 | `观测` |
| `graphwar_audio_control.rs`（7/16） | — | [`docs/archive/111`](archive/111-audio.md)：SoundHandler / `-15f` / `-5f` / 32767 归一化已还原，但没接进 `src/`（`client/` 是仿制） | `观测` |
| `graphwar_backend.rs`（6/12） | — | `docs/19` §3：联机层**不是**广告；读出 15 个方法名（`start_server` / `lan_broadcaster` / `broker`…），不是 Godot 类 | `观测` |
| `graphwar_button.rs`（6/3） | — | `docs/02 §16.3`：类名 `GraphwarButton` + 4 个锚函数，方法表未读 | `观测` |
| `graphwar_campaign_control.rs`（1/1） | — | `docs/10` §7：21 关数据已从 `0x4ad380` 解出、`campaign.save` 格式已解；未落码 | `观测` |
| `graphwar_client_connection_handler.rs`（8/16） | — | [`docs/archive/134`](archive/134-net-client.md) 只覆盖 `client/` 的 GDScript 联机；原版 Rust handler 未复原 | `观测` |
| `graphwar_color_manager.rs`（4/6） | — | [`docs/archive/102`](archive/102-color-assignment.md)：两张 6 色队色表 + 随机起点线性探测已解出；无实现 | `观测` |
| `graphwar_computer_player_manager.rs`（5/27） | — | `docs/02 §16.3`：bot 名表 / 线程串已定位（推断档）；AI 的算法在 function_evolutionator 里，但**调度**（一人一线程？）未证 | `观测` |
| `graphwar_crash_reporter.rs`（0/0） | — | `docs/02 §16.3`：`user://crash_log.txt` 等串已定位；**0 个 panic 锚** | `观测` |
| `graphwar_draw_util.rs`（1/4） | — | [`docs/archive/140`](archive/140-plane-visual.md)：准备圈/弹道画法已从机器码扒出；绘制落 `client/` GDScript | `观测` |
| `graphwar_effect_manager.rs`（1/3） | — | `docs/02 §16.3`：全仓库零线索（1 个锚） | `观测` |
| `graphwar_entity_effect_manager.rs`（3/4） | — | `docs/02 §16.3`：3 个锚，无字符串线索 | `观测` |
| `graphwar_function_input.rs`（13/33） | — | `docs/02 §16.3`/`docs/149`：解析器 `0x4ed670` 体内唯一的 Location 锚是 `math_function.rs:75/285` ⇒ 解析器**不是**本模块的代码；本模块本体（13 个归属函数）未复原 | `观测` |
| `graphwar_event_queue.rs`（0/0） | `src/graphwar_event_queue.rs` | **不是 manager**：`GraphwarGameClient` 以 `Rc<RefCell<>>` 持有（`new+0xcdc`），其余 manager 拿 `Weak`；`add_event` 有 200 余个直接调用点 ⇒ 全游戏发件箱。反常：`send_buffer` 只 1 个直接调用者（`docs/16` §33） | `观测` |
| `graphwar_game_client.rs`（36/59） | `src/graphwar_game_client.rs` | 归属函数最多的模块（36 个）；只有 `docs/archive` 的调用形态观测 | `观测` |
| `graphwar_game_info.rs`（0/0） | `src/graphwar_game_info.rs` | `GameInfo`（9 字段）的原版归属地 —— serde impl 全路径 `graphwarrust::graphwar_game_info::…`（`docs/16` §30.9）；我方结构体仍在 `src/events.rs`，本文件只 `pub use` 复用 ⇒ 见 §17.4 | `观测` |
| `graphwar_game_recorder.rs`（2/4） | — | `docs/02 §16.3`：2 个锚；"对局录制"只是按名字猜的 | `观测` |
| `graphwar_graphics_manager.rs`（6/8） | — | `docs/02 §16.3`：6 个锚，无字符串线索；与 texture_loader 的分工未分辨 | `观测` |
| `graphwar_lan_broadcaster_v6.rs`（4/4） | — | `docs/07`、[`docs/archive/24`](archive/24-network-protocol.md)：局域网广播报文已抓包；`src/` 无实现 | `观测` |
| `graphwar_lan_vbox.rs`（11/19） | — | `docs/02 §16.3`：类名 `GraphwarLanVBox` + 11 个锚，语义未解 | `观测` |
| `graphwar_level_manager.rs`（40/590） | `src/graphwar_level_manager.rs` | 锚点最密（590 个 Location / 40 个函数）；只有 [`docs/archive/118`](archive/118-campaign-data.md) §2 的入口观测 | `观测` |
| `graphwar_lobby_control.rs`（1/6） | — | [`docs/archive/112`](archive/112-meta-managers.md) 只有调用关系；界面在 `client/` GDScript | `观测` |
| `graphwar_local_player_manager.rs`（3/15） | — | [`docs/archive/112`](archive/112-meta-managers.md) §13 记录结构观测（0x519f40/0x51a570/0x51a610）；无实现 | `观测` |
| `graphwar_logger.rs`（2/2） | — | [`docs/archive/112`](archive/112-meta-managers.md) §15.2.6：log 入口结构观测（0x3b6c70/0x44dd60）；无实现 | `观测` |
| `graphwar_long_press_animation.rs`（7/7） | — | `docs/02 §16.3`：类名 + 5 个锚；动画常量未解 | `观测` |
| `graphwar_mode_manager.rs`（2/6） | — | [`docs/archive/88`](archive/88-coverage-matrix.md) §7：TurnMode/FunctionMode/AxisMode/TimeMode 的取值已解；模块本体未复原 | `观测` |
| `graphwar_player_config.rs`（0/0） | `src/graphwar_player_config.rs` | `PlayerShowcase` 读的 config（名字 `+0x00` / 皮肤 `+0x60` / 脸 `+0x78` / 帽 `+0x90` / 变更计数 `+0xa8`）；存档分隔符未解（`docs/16` §33） | `观测` |
| `graphwar_module_container.rs`（20/1） | `src/graphwar_module_container.rs` | `docs/02 §22`（2026-11 全解）：类型本体 = `HashMap<TypeId, Rc<dyn Any>>`（48 字节 / 1 字段，**没有任何 manager 偏移**）；3 个泛型方法 × 25 型 = 68 个单态化，两架构地址全定名；`add_module`/`get_module` 零 Location 锚是**正确结果**（无 panic 点） | `观测` |
| `graphwar_name_manager.rs`（3/3） | — | [`docs/archive/112`](archive/112-meta-managers.md) §0/§15.2.2：`HashMap<u32,String>`、`name_info_event`=60 逐位解出；无实现 | `观测` |
| `graphwar_nodes.rs`（11/1） | — | [`docs/archive/112`](archive/112-meta-managers.md) 有结构观测；无实现 | `观测` |
| `graphwar_player_manager.rs`（3/6） | — | `docs/02 §16.3`：`RemovePlayerButton` 串池（推断）；3 个锚未解 | `观测` |
| `graphwar_player_screen_control.rs`（8/22） | — | `docs/02 §16.3`：弹窗名串池（推断）；界面在 `client/` GDScript | `观测` |
| `graphwar_rank_manager.rs`（4/4） | — | [`docs/archive/112`](archive/112-meta-managers.md) §5：`RankInfo` 判别值 67、结构观测；段位算法在本模块内**算不出来**（负结果） | `观测` |
| `graphwar_replay_control.rs`（2/9） | — | [`docs/archive/133`](archive/133-replay-player.md) 的回放播放器在 `client/` GDScript。⚠ `graphwar_replay_player.rs` 里的 `ReplayPlayer` 是**我方自定**的播放模型（§17.4），不能算作本模块 | `观测` |
| `graphwar_replay_reader.rs`（0/0） | `src/graphwar_replay_reader.rs` | 2/2：**文件读取**归它（`FileAccess::open` + `get_buffer` + `GzDecoder` + `StrSearcher` 逐行 → `Vec<EventInfo>`，被调者里零时间函数）；**时钟**归 `graphwar_replay_player.rs`（`tick += dt*60*speed`）（`docs/09` §12） | `观测` |
| `graphwar_root_node.rs`（23/178） | `src/graphwar_root_node.rs` | 主场景节点；[`docs/archive/125`](archive/125-playscreen.md) 只有调用形态观测 | `观测` |
| `graphwar_server_broker_handler.rs`（3/5） | — | 原模块是**客户端侧**的 broker 处理器；`src/_scaffold/broker.rs` 是我方自建的服务端，**不是**它的复原（[`docs/archive/115`](archive/115-broker.md)） | `观测` |
| `graphwar_stream_buffer.rs`（0/0） | `src/graphwar_stream_buffer.rs` | 2/2：**不是 TCP 拆包队列** —— 内部无字节队列，靠 `TcpStream::peek` 前瞻。写侧 u16 大端(len) + 两段 `write_all`（限 0xffff）；读侧 peek 2 → 校验 ≤0x1000 → peek(len+2) 不足即 `Ok(None)`（**一个字节都不消费**）→ `read_exact` 整帧取走。顺带结掉 `docs/09` §11.7#4：`…4a` 是「整帧未到」，不是 EOF（`docs/09` §12） | `观测` |
| `graphwar_setup_control.rs`（21/70） | `src/graphwar_setup_control.rs` | [`docs/archive/137`](archive/137-pixel-fidelity.md) 有像素级观测；界面在 `client/` GDScript | `观测` |
| `graphwar_soldier_manager.rs`（4/5） | — | `docs/02 §16.3`：`RemoveSoldierButton` 串池（推断）；4 个锚未解 | `观测` |
| `graphwar_target_manager.rs`（3/4） | — | [`docs/archive/123`](archive/123-target-reset.md)：重置规则形状已钉住，判定点未知（397 份回放 0 次部分命中）；`src/` 只有 `Target` 数据结构 | `观测` |
| `graphwar_team_manager.rs`（7/10） | — | `docs/02 §16.3`：`Team1Container`/`Team2Container` 串池（推断）；7 个锚未解 | `观测` |
| `graphwar_video_writer.rs`（3/4） | — | `docs/02 §16.3`：3 个锚，无字符串线索 | `观测` |
| `graphwar_ban_list.rs`（0/2） | `src/graphwar_ban_list.rs` | 🆕 **T112 新补行**（旧清单整模块没有）：Android `.symtab` 真名 `GraphwarBanList::new`（`0x4086a0`）/ `is_connection_banned`（`0x408460`）；96 B 值 + 120 B `RcInner<RefCell<…>>`，两张表 ctrl+0x00/mask+0x08/items+0x18/hasher+0x20。**Linux `.so` 里 `src/graphwar_ban_list.rs` 串 0 次** ⇒ 旧 Location 口径看不见它。封禁的可见效果 = 入队 `"You have been kicked."`（`docs/06` §153.3/§157） | `观测` |
| `graphwar_version.rs`（0/1） | `src/graphwar_version.rs` | 🆕 **T112 新补行**：Android `.symtab` 唯一函数 `graphwar_version_get_full_version`（`0x3913e4`），返回**编译期常量** `"2.0.60"`（4 处立即数拼 6 字节 + sret 3 字）；Location 串同样 0 次（`docs/06` §157） | `观测` |
| `graphwar_id_maker.rs`（0/0） | — | 🆕 **T112 新补行，且 `FUNC = 0`**：Android `.symtab` 只剩 1 个 `LOCAL OBJECT`（`graphwar_id_maker::GraphwarIdMaker::get_unique_id::CURRENT_ID`，4 B @ arm64 `0x8b4378`），`get_unique_id` 本体被内联 ⇒ **只数 FUNC 就会漏掉整个模块**（T109 数 65 而非 66 的原因）。缺的证据：`CURRENT_ID` 的初值/步进 + 调用点。**我方未做**（`docs/06` §157.3） | `未做` |
| `graphwar_texture_loader.rs`（1/1） | `src/graphwar_texture_loader.rs` | 🔀 **T112 从 §17.2 移回**：名字带 `graphwar_` 前缀 ⇒ `scope=graphwar`（旧表把它记成 `other` 是分类错，不是它不在原版）。**4 个函数，不是 1**（旧记 1 是 Location 口径下限：三个 getter 从不 panic）。三张 `HashMap<String,_>` @ `+0x150/+0x180/+0x1b0`（步长 `0x30`、表项 `0x28`），按名字 memcmp，21 KB 饿汉加载；唯一构造点 `0x39a328` 在 `GraphwarRootNode` 的 `INode` impl 里（`docs/16` §31/§32） | `观测` |

### 17.2 `scope=other` 的 16 个模块（16 个都不带 `graphwar_` 前缀）

> **口径**：`scope=other` 的模块数 **16**（`awk -F'\t' '$2=="other"' docs/coverage-matrix.tsv | wc -l`），
> 合计 **96** 个可归属函数（T112 前是 97：`graphwar_texture_loader` 归回 `scope=graphwar` 后少 1）。
> 标题里旧的「12 个」是按文件名前缀数出来的，既不代表模块数、也不代表函数数；
> 旧版还有「`graphwar_texture_loader.rs` 带前缀但归 other」这条例外 —— **T112 起取消**：
> 带 `graphwar_` 前缀的一律 `scope=graphwar`（见 §17.1 末行），所以本节 16 个**全部**不带前缀。

下表 16 个文件名都不带 `graphwar_` 前缀，但**是游戏自己的模块**（§9 提醒过：`entity_drawer.rs` /
`effect_drawer.rs` 虽无前缀，确实是游戏代码）。T112 起本节不再有 `graphwar_texture_loader.rs`（归回 §17.1）。
**逐行核对**（差集必须为空）：
```bash
awk -F'\t' '$2=="other"{print $1}' docs/coverage-matrix.tsv | sort > /tmp/o.txt
sed -n '/^### 17.2/,/^### 17.3/p' docs/02-module-map.md \
  | grep -o '^| `[a-z0-9_]*\.rs`（' | sed 's/^| `//; s/`（.*//' | sort > /tmp/d.txt
comm -3 /tmp/o.txt /tmp/d.txt
```

| 原版模块（函数/锚点） | 我们的文件 | 依据（锚点 / 函数名 / 文档） | 状态 |
|---|---|---|---|
| `math_function.rs`（7/15） | `src/math_function.rs` + `src/math_function/to_text.rs` | **2026-11-07 更正（`docs/16` §24.4 第 2 行）**：`math_function.rs:285:28` 全库唯一引用指令是 `0x4ece8f` ⇒ 属 **`0x4ec160`**（`to_string`）；解析器 `0x4ed670` 自己引的是 `math_function.rs:75:10`（另有一条 regex 池 `350:17`）。旧文那句是 `class_probe` v1 的 `+0x1000` artifact（`0x4ece8f + 0x1000 = 0x4ede8f` 被归给了 `0x4ed670`）。求值器 `0x4eb9d0` 与它同层；token → 文本 `0x4ec160` 的 panic 分支同样引 `math_function.rs:285:28`（[`docs/archive/119`](archive/119-token-to-text.md) §4.6，指令级）。原目录 `function/`。**同一个原版文件**，我方按"解析/求值"与"反向打印"拆两份。另见 `polish_notation_converter.rs` 的正名（本轮更正） | `一一对应` |
| `polish_notation_converter.rs`（1/2） | — | **2026-11-07 再更正**：本模块的锚函数是 **`0x4f5450`**（引用指令 `0x4f5789` / `0x4f577c`，`docs/16` §24.4 第 3 行），不是 `0x4f57d0` —— 后者是 `class_probe` v1 的 `+0x1000` artifact。**也不是** `0x4ec160`（那是 `to_string`）。旧矩阵把 `src/math_function/to_text.rs` 记在这里 —— 但 `0x4ec160` 的 panic 分支引的是 `math_function.rs:285:28`（[`docs/archive/119`](archive/119-token-to-text.md) §4.6），按锚点应归 `math_function.rs`。⇒ `to_text.rs` 移到 `src/math_function/`，本模块改记 `未实现` | `逐位` |
| `entity_drawer.rs`（14/36） | `src/entity_drawer.rs` | `EntityDrawer::draw` = vaddr `0x4b2890`（GOT 槽 + `.rela.dyn` 定位 `draw_arc`/`draw_polygon` 六个调用点）；每条常量都标了 `.rodata` 槽与指令地址（[`docs/archive/140`](archive/140-plane-visual.md)）。⚠ 只覆盖 `draw` 一个函数，本模块另有 13 个锚函数未做；且我方只还原到"图元清单"层（不复现 gdext 调用） | `一一对应（部分）` |
| `effect_drawer.rs`（11/17） | — | `docs/02 §2` 确认是游戏自己的特效绘制模块；无实现 | `观测` |
| `axis_drawer.rs`（6/3） | — | [`docs/archive/88`](archive/88-coverage-matrix.md) §7 记录了 AxisMode 的 4 个取值；绘制本体未落码 | `观测` |
| `obstacle_drawer.rs`（2/7） | — | 除模块名外没有一条能指到地址或报文的观测 | `观测` |
| `function_drawer.rs`（1/1） | — | 除模块名外没有任何观测 | `观测` |
| `button_manager.rs`（2/3） | — | 除模块名外没有任何观测 | `观测` |
| `function_button_manager.rs`（2/3） | — | 除模块名外没有任何观测 | `观测` |
| `function_history_recorder.rs`（1/3） | — | 除模块名外没有任何观测 | `观测` |
| `player_showcase.rs`（10/18） | — | 除模块名外没有任何观测（`PlayerShowcase` 类名见 `docs/02 §16.2`） | `观测` |
| `server_broker_request_connection.rs`（0/1） | — | [`docs/archive/115`](archive/115-broker.md) 只覆盖 broker 线格式；这个连接对象本身没看过 | `观测` |
| `backtracer.rs`（0/0） | `src/backtracer.rs` | panic 钩子写 `user://crash_log.txt`；**两侧都没有 `Backtrace::capture`**（名字误导）（`docs/16` §33） | `观测` |
| `function_token.rs`（0/0） | `src/function_token.rs` | 16 B token `{tag,value}` + 字符串表；tag 20 = 无效、`(` = 18、`)` = 19、**`ˆ`(U+02C6) 也是 `^`**（`docs/16` §33） | `观测` |
| `time_probe.rs`（0/0） | — | 🆕 **T112 新补行**：`FUNC = 0` 且 `OBJECT = 0`，Android 2.0.60 里只剩一条 泛型实例化 `core::ptr::drop_in_place<graphwarrust::time_probe::TimeProbe>`（⇒ `TimeProbe` 是会被 drop 的值类型）；`docs/02` §18.3 在 2024-07-30 版上记的同样「0 函数 / 0 方法，只在 impl / 泛型实参里露面」⇒ 两版一致。**我方未做**；缺的证据：`TimeProbe` 的字段与用途（既无 Location、也无自有符号，静态侧只能拿到类型名）。⚠ 它是唯一一个 **J1（定义路径）看不见、只有 J1'（任意路径）才看见**的模块（`docs/06` §157.2） | `未做` |
| `weak_caller.rs`（39/2） | `src/weak_caller.rs` | 结构 = `Weak<RefCell<T>>`，一个类型参数、8 字节、`self` 按值消费（尾部自减弱计数，调用方必须 clone）；`upgrade()==None` ⇒ 静默跳过返回 `()`；唯一 panic 是 `RefCell` 已被可变借出。是 `call_0<F>` / `call<A,F>` **两个**泛型 × 26 个类型，不是回调派发器；39/39 个单态化在 x86 目标里（23 个 `call` + 16 个 `call_0`，两块各自无空洞），第 40 个符号 `0x3d4fa0` 查明是内联了 `call` 的 `GraphwarGameRecorder` 方法（§34） | `观测` |

> 🟢 **日期更正 2026-11-26（T22 / `task-19`）：本表 905、907–915 共 10 行原标 `未实现`，同批过期。**
> 状态词已按 `docs/coverage-matrix.tsv` 的 `status` 列改为实测值：`polish_notation_converter.rs` 是 **`逐位`**
> （T13 把唯一可归属函数 `0x4f5450` 对拍成 18/18，见 `docs/06` §64），其余 9 行是 `观测`。
> 同样只改状态词：「我们的文件」列的 `—` 与「依据」列里「无实现 / 绘制本体未落码 / 除模块名外没有任何观测」
> 仍是旧原文（依据列冻结），现状见 `docs/coverage-matrix.tsv` 的 `ours_file` 列。

> `weak_caller.rs`（39 个函数）**已补进上表末行**（`39/2`，`orig_funcs=39` / `anchors=2`）。~~它是第三方依赖库，不算游戏代码~~ —— **审计 2026-11-08 更正**：这条旧判据已被 **§34** 推翻（符号表里 `graphwarrust::weak_caller` 的 27 个 direct 符号 ⇒ **crate 内模块**，不是第三方），所以它的 39 个可归属函数**要计入**总账（`docs/149` 的 scope=`other` 一档 97 个里就含它；430 + 97 = 527）。旧口径 `dep` / 40 个函数均已作废。

### 17.3 我方自造（`src/_scaffold/`，无原版对应）

`AGENTS.md` 铁律 3：**我们自造的东西不许挂原版名**。下列文件全部移进 `src/_scaffold/`，
目录里有一份 [`README.md`](../src/_scaffold/README.md) 说明"这些不是原版的东西"。

| 我们的文件 | 做什么 | 依据 / 说明 | 状态 |
|---|---|---|---|
| `src/_scaffold/api.rs` | 内核 → GDScript / JSON 的对外 API（`GW2Rebuild.path_calculate`）；原版没有这一层（它本身就是 Godot 模块） | [`docs/archive/108`](archive/108-client-rebuild.md) §2.3 / [`docs/archive/116`](archive/116-kernel-api.md) | `我方自造（无原版对应）` |
| `src/_scaffold/protocol.rs` | 报文编解码装配层（`Frame` / `parse_message` / `emit_*`）；原版没有同名模块，编解码分散在各 handler 里 | `docs/07`/[`docs/archive/33`](archive/33-server-handshake.md) 的抓包口径 | `我方自造（无原版对应）` |
| `src/_scaffold/broker.rs` | **我们自己的一台** broker 服务端；原版只有连 broker 的客户端，没有服务端 | [`docs/archive/115`](archive/115-broker.md) | `我方自造（无原版对应）` |
| `src/_scaffold/capi.rs` | C ABI，纯为把实现暴露出去做对拍（ctypes）；原版无此物 | — | `我方自造（无原版对应）` |
| `src/_scaffold/gdext.rs` | GDExtension 入口脚手架（`gdext_rust_init`）；原版入口在 Godot 模块侧，不在 §17.1/§17.2 那 82 个模块里 | [`docs/archive/116`](archive/116-kernel-api.md) | `我方自造（无原版对应）` |
| `src/_scaffold/gdext_class.rs` | `classdb_register_extension_class4` 的封装（同上） | [`docs/archive/116`](archive/116-kernel-api.md) §3 | `我方自造（无原版对应）` |
| `src/_scaffold/rng.rs` | ChaCha12 的重写；原版是 `rand_chacha` crate，不是游戏模块 | [`docs/archive/53`](archive/53-rng-found.md) | `我方自造（无原版对应）` |
| `src/_scaffold/replay_inflate.rs` | 手写 DEFLATE / gzip；原版用第三方 crate | [`docs/archive/133`](archive/133-replay-player.md) §6 | `我方自造（无原版对应）` |
| `src/_scaffold/replaydiff.rs` | 回放**消息级**对拍器（工具） | [`docs/archive/136`](archive/136-replay-diff.md) | `我方自造（无原版对应）` |
| `src/_scaffold/diffconv.rs` | 上一条的收敛层（工具） | [`docs/archive/142`](archive/142-diff-converge.md) | `我方自造（无原版对应）` |
| `src/_scaffold/ai_explain.rs` | AI 决策链解释器（工具）：把 evolutionator 的零件按原版顺序跑一遍并留痕 | `docs/147` | `我方自造（无原版对应）` |

**为什么 `events.rs` 不在这里**：它是原版 `graphwar_event.rs` 的复原（**74** 个具名变体 + 判别值，见 §17.1），
不是桥接层。`game.rs` / `plane.rs` / `server.rs` / `turnstate.rs` 同理。

> 📌 **`src/_scaffold/` 的规模（现值）**：`ls src/_scaffold/*.rs | wc -l` = **31** 个 `.rs`。上表只列
> **桥接 / 工具**那 11 个；其余是：**17 个 `*_class.rs`**（GDExtension 类壳，逐个在 `docs/16` 各节登记，
> 例：`axis_drawer_class.rs` → `docs/16` §31、`entity_drawer_class.rs` → §34、三个「基类不是 `Control`」的 → §35、
> `graphwar_button_class.rs` → §36）、`play_flow_class.rs`
> （播放屏/回合驱动的外壳，`docs/16` §52）、`replay_driver.rs` / `replay_driver_class.rs`（`docs/16` §57）、
> `gdext_mod.rs`、`mod.rs`。**判据不变**：凡在 `_scaffold/` 下就是自造物，不许挂原版名。

> **`src/_scaffold/root_wiring.rs` / `graphwar_root_node_class.rs` 不在上表**：它们是
> **22 个 manager 的装配器 + 它在 Godot 侧的观测口**（原版这两件事在 `GraphwarGameClient::new`
> 与各节点的实现里，`docs/16` §41），不是"桥接 A 到 B"那一类，所以没有进 §17.3 的桥接清单。
> 它们身上有一个**判据口径**要单独记住：**槽位复原档位** `wired` / `layout` / `assembled` / `stub`
> （判据写在 `src/_scaffold/root_wiring.rs` 的模块文档，全表与逐槽理由在 `archive/156-client-rounds.md` §47）。
> ⚠️ 别把它和 `SlotKind` 混起来：`SlotKind` 是**容器类型来源**（容器里直接装原版模块类型 = 17 个，
> 装 `_scaffold` 包装 = 5 个，`container_real_manager_count()` / `container_stub_manager_count()`
> 数的就是这两个），档位回答的是"这一槽离原版还有多远"（2026-11 任务 28 定）。
> 读 `module_slot_status()` 的返回值时，`stub` 的是 **1** 个，而 `SlotKind::Stub` 的是 **5** 个。

> ⚠️ **§8 与本节的"归属函数数"口径不同**：§8 那张表来自 `fixtures/module_map.tsv`（按"体内引用本模块"粗算，
> `game_client` 记 **68**），本节来自 `docs/coverage-matrix.tsv`（按 `panic::Location` 锚，
> `game_client` 记 **36**，19 个 contested 压平）。**两个都对，但回答的问题不同**：
> §8 回答"这个模块的代码被哪些函数引用"，本节回答"有多少函数能逐条归属到本模块"。
> 引用时请写清用的是哪个口径（`docs/16` §17.1 有更细的对比）。

### 17.4 混装与待拆（`AGENTS.md` 铁律 2 的登记表）

一个文件里混了原版**多个**模块、而"边界在哪"没有证据 ⇒ **不猜、不搬**，登记在这里。
**反向也成立**：原版一个模块被我方按主题拆进两个文件、或某个构造的归属与"原版在哪个模块"对不上，
同样登记 —— 否则下一个人会按文件名误读归属。

| 我方文件 | 混了哪些原版内容 | 证据 | 为什么现在不拆 |
|---|---|---|---|
| ~~`src/events.rs`~~ | ~~graphwar_event.rs（主体：`enum Event` **74** 变体）+ graphwar_event_handler.rs（`DISPATCH_NAME_TAGS` 名字→判别值表）+ **`GameInfo`**（原版属 graphwar_game_info.rs）~~ | [`docs/archive/114`](archive/114-event-tags.md) §3；`GameInfo` 的 serde impl 全路径是 `graphwarrust::graphwar_game_info::…`（`docs/16` §30.9） | **2026-11-26 部分结案（T30 / `task-27`）**：`graphwar_event_handler` 与 `graphwar_remote_event_handler` 两个模块**已各建同名文件**（`src/graphwar_event_handler.rs` 装 `DISPATCH_NAME_TAGS`/`NAMED_VARIANT_COUNT`/`Event::from_dispatch_name`；`src/graphwar_remote_event_handler.rs` 装证据行、0 函数体），`events.rs` 用 `pub use` 保老路径、**调用方零改动** ⇒ 台账 `0x3d3630`/`0x3d38f0`/`0x3dee00`/`0x3e5910` 四条 `mismatch` 转 `match`（`docs/06` §80）。**仍未拆**：`GameInfo` 属 `graphwar_game_info.rs`（有证据），但那是另一个模块的搬家，不在 T30 允许清单 | `混装（仅剩 GameInfo，待拆）` |
| `src/game.rs` | graphwar_game_state_manager.rs（主体：一局的状态/开火/胜负）+ graphwar_function_manager.rs（`SoldierFunctions`、`FunctionSlot`） | [`docs/archive/41`](archive/41-turn-state-machine.md)/[`docs/archive/112`](archive/112-meta-managers.md) §2.1 | 两者共用同一个 `Match`，槽表是它的字段；按函数切会让两边互相引用。⚠ 同模块的**事件层**已独立成 `src/graphwar_game_state_manager.rs`（`docs/161` §2.4），剩下的是"运行实体"这一半 |
| `src/plane.rs` | graphwar_plane.rs（**只剩掩膜**：像素变换已搬走）+ graphwar_plane_pos_manager.rs（`px = 20x + 500` 的换算）+ graphwar_obstacle_manager.rs 的掩膜 | `docs/08`/[`docs/archive/39`](archive/39-punch-hole.md)/[`docs/archive/140`](archive/140-plane-visual.md)；`plane.rs` 文件头自述变换「已搬走……保留 `pub use` 再导出」 | 三者的函数在二进制里就是分开的，但我方只实现了"点/掩膜"这一层，尚未逐函数对齐。⚠ `graphwar_plane_pos_manager.rs`（24 B 布局 + `PosInfo` 两方向）与 `graphwar_obstacle_manager.rs`（80 B 布局）已各自建文件，**布局归各文件、掩膜逻辑仍在本文件** |
| ~~`src/server.rs`~~ | ~~graphwar_server_connection_handler.rs（主体：新连接 7 条同步）+ graphwar_tick_handler.rs（`on_tick_request`，`src/server.rs:112`）~~；**`0x4500c0` 不属这两个模块** —— 按 `panic::Location` 归 graphwar_game_server.rs（`src/graphwar_game_server.rs:219–222`，`docs/06` §65 / §72） | [`docs/archive/33`](archive/33-server-handshake.md)/[`docs/archive/112`](archive/112-meta-managers.md) §15.3；`on_tick_request` 现在只是转调 `graphwar_tick_handler::tick_at` | **2026-11-26 已拆（T30 / `task-27`）**：`RoomState`/`on_new_connection`/`to_wire` 搬进 `src/graphwar_server_connection_handler.rs`（同名文件），`server.rs` 只留 `on_tick_request` 薄封装 + 一条 `pub use` 再导出 ⇒ 台账 `0x45a560`/`0x45a6b0`/`0x45a7b0`/`0x45aab0`/`0x45ad30`/`0x45b020` 六条 `mismatch` 转 `match`（`docs/06` §80）。**仍未做**：那 6 个有锚函数的**函数体**（0 个落码） | `一一对应（文件名；函数体未落码）` |
| `src/turnstate.rs` | graphwar_game_state_manager.rs（与 `src/game.rs` 同模块：状态枚举 + 迁移表） | [`docs/archive/41`](archive/41-turn-state-machine.md) | 与 `game.rs` 同属一个原版模块，我方按"迁移表 / 运行实体"拆成两份；原版名现在落在 `src/graphwar_game_state_manager.rs`（事件层），本文件与 `game.rs` 是同一模块的另两半 ⇒ 登记但不拆 |
| `src/graphwar_function_evolutionator.rs` | 原版 graphwar_function_evolutionator.rs + **我方接线层** `SoldierEvolver`（`:884`）/ `FunctionSlot`（`:773`）/ `SoldierFunctions`（`:795`）的用法 | [`docs/archive/98`](archive/98-shooter-selection.md) §3/§7、[`docs/archive/117`](archive/117-server-wiring.md) | 接线层（把进化结果写进哪个槽、什么时候跑）在原版的 computer_player_manager 里，**未还原**；现在混在进化器文件尾部，待 `computer_player_manager` 落地后迁出 |
| `src/graphwar_replay_player.rs` | 原版 graphwar_replay_player.rs（解析/推进）+ **我方自定**的 `ReplayPlayer` 播放时钟（`:660`） | [`docs/archive/133`](archive/133-replay-player.md) §4（自述"我们自定，原版未观测"） | 播放时钟是我们为了让客户端能播而设计的，原版没有对应函数；等 `graphwar_replay_control.rs` 落地后迁进 `_scaffold/`。⚠ 文件**读取**已切开：归 `src/graphwar_replay_reader.rs`（`docs/09` §12） |
| `src/graphwar_shot_calculator/settle.rs` | 原版 graphwar_shot_calculator.rs 的 `0x3c2bc0`（开火结算主函数） | [`docs/archive/86`](archive/86-simultaneous-turns.md)/[`docs/archive/122`](archive/122-self-hit.md) | `0x3c2bc0` 没有 panic 锚，函数体也**没有**逐条还原（逐位的是行为）；边界只能按主题切 |
| `src/effect_drawer.rs` ⚠️**原版是单文件** | 原版 `effect_drawer.rs`（`EffectDrawer` 6 个方法 + `EffectData::new`）；**PR #1 曾把粒子组与运行时拆成 `src/effect_drawer/{particles,runtime}.rs` 两个新文件** | **文件边界证据**（`AGENTS.md` §0.4）：Android 2.0.60 `.so` 的 `src/*.rs` 串里只有 `src/effect_drawer.rs`（带 `:507` 行号）；DLL 符号只有 `EffectDrawer` / `EffectData::new` / `step_effect`，**没有** `particles`/`runtime`/`EffectGroup`。内容侧证据见 PR #1 的 `fixtures/windows_effect_construction.json`（本分支未收夹具） | **2026-11-30 已并回单文件（T150）**：两块内容以**内联模块**（`pub mod particles` / `pub mod runtime`）落在 `src/effect_drawer.rs` 末尾 ⇒ 引用路径 `crate::effect_drawer::{particles,runtime}::…` 逐字不变、调用方零改动，但物理上只有**一个** `.rs` 文件，`src/effect_drawer/` 目录已删。⚠ 同节 §21 的 effect_drawer 五行 `src_line` 在本轮**之前就已过期**（复核：`7b1b844` 的 `src/effect_drawer.rs:356/479/291/456/250` 分别落在 `Vec2D` 运算、`Phase` 枚举、注释与 `{` 上，不是 `draw`/`ready`/`process`），本轮未重算，登记在此 |
| `src/graphwar_level_generator/tables.rs` | 原版 graphwar_level_generator.rs 的 ziggurat 常量表 | [`docs/archive/53`](archive/53-rng-found.md)/[`docs/archive/55`](archive/55-level-generator-closed.md) | 纯数据；拆出来只为让主文件可读，不需要边界判断 |
| `src/graphwar_level_manager.rs` | 原版 graphwar_level_manager.rs + **可能属于 `graphwar_campaign_control.rs`** 的 `level_info`(`0x4ad380`) 与 `campaign.save` 簇(`0x417ef0`/`0x418170`/`0x4183b0`) | 这三处**都没有 Location 锚**；`docs/10` §12.6 | 无锚 ⇒ 归属只能靠调用形态，证据不足。`src/graphwar_campaign_control.rs` 已按 §17.4 的规矩落了**自己那份**（`LEVEL_INFO` / `encode_save`），但 `level_manager` 里那份**没删**，两份由 `tests/campaign_data.rs` 的 `table_matches_level_manager_copy`（`:538`）逐字段钉住（⚠ 文件头另写的 `save_cluster_matches_level_manager_copy` **2026-11-26 已补写** —— 此前全库零命中，见 §17.4 末尾「判不清」第 6 条）；删旧副本留给能改 `level_manager.rs` 的任务 |
| ~~`src/graphwar_play_screen_control.rs`~~ | ~~原版 graphwar_play_screen_control.rs（10 个可归属函数）+ **`ShotLifecycle`** + **`LevelRules`**~~ | **2026-11-26 已按 `Location` 证据搬走**：`handle_tick`（`0x470840`，`[0x470840,0x470b70)`）与 `execute_results`（`0x472470`，`[0x472470,0x473520)`）的 `panic::Location` 都指向 **`src/graphwar_game_state_manager.rs`**（`tools/class_probe.py func 0x470840` / `func 0x472470`，输出里两条 `'src/graphwar_game_state_manager.rs'`） | **已结案**：`ShotLifecycle` + `ShotPhase` / `KillKind` / `PlannedKill` / `ShotEvent` / `SettleOutcome` / `LifecycleSnapshot` 全部搬进 `src/graphwar_game_state_manager.rs` §6；`play_screen_control.rs` 只剩播放屏自己的东西（节点名 / 控件模式 / 订阅 / 胜负横幅）+ 一段指针注释。行数 1754→**1396**，GSM 527→**883**；`cargo test` 1762/0 不变。**`LevelRules` 也结案了（2026-11-26，任务 T14）**：胜负判据三个函数的 `panic::Location` **全在 `src/graphwar_game_state_manager.rs`** —— `0x473520`（`get_alive_teams`）= `:867 :868 :869 :875 :876`；入口 `0x4759f0`（含上限 `0x475a64`、两队 `0x475a80`/`0x475a88`）= `:191 :256 :839 :840 :847 :848 :851 :852 :859 :860 :905 :906`；胜方字节 `0x4780c0`（表 `0x478133`–`0x478236`）= `:223 :224 :230 :231 :256`。⇒ `LevelRules` + `LevelKind`/`MatchState`/`Verdict`/`TARGET_TEAM` 原版属 **graphwar_game_state_manager.rs**；**2026-11-26 已搬（任务 T24 / `task-21`）**：这一族 + 一节证据注释落 `src/graphwar_game_state_manager.rs` §7，`play_screen_control.rs` 只留一条 `pub use` 再导出（**公开路径不变、调用方零改动**）。行数 `play_screen_control.rs` 1396→**1124**、GSM 883→**1195**，`cargo test` 1769/0 不变；台账 `fixtures/boundary_audit.tsv` 的 527 行里 `0x473520`/`0x4759f0`/`0x4780c0` 三行 `loc_main_file` 全 = `src/graphwar_game_state_manager.rs`（`docs/06` §74）；`docs/16` §53.2 末尾那句"它的归属没有新证据"**已作废**。证据见 `docs/06` §59.2（`tools/unknowns_report.py --only levelrules`；自校验 `0x4ed670` → `math_function.rs` 通过。⚠ 旧写法把 `0x4eb9d0` 也写成"应落 math_function.rs"，**按 Ghidra 函数边界它其实没有锚**：那条 `math_function.rs:184` 的 Location 在 `0x4ebbce`，属同一 FDE 的另一个入口 `0x4ebb68`，见 `docs/06` §74.2） |

> 📌 **现值核对（`src/` 实测；只记"现在在哪"，不改上面任何一行的判据）**
>
> | 我方文件 | 现在到哪了 | 依据 |
> |---|---|---|
> | `events.rs` | **部分拆（2026-11-26 T30）**：`enum Event` + `GameInfo` 仍在；`DISPATCH_NAME_TAGS` / `NAMED_VARIANT_COUNT` 只剩 `pub use`（实现在 `src/graphwar_event_handler.rs`） | `grep -n 'pub use crate::graphwar_event_handler\|pub struct GameInfo' src/events.rs` |
> | `game.rs` / `turnstate.rs` | **部分拆**：事件层已独立（`src/graphwar_game_state_manager.rs`，`pub mod` 在 `src/lib.rs:131`）；`SoldierFunctions` 的字段仍在 `Match` 里 | `grep -n 'graphwar_game_state_manager' src/lib.rs`；`grep -n 'SoldierFunctions' src/game.rs` |
> | `plane.rs` | **部分拆**：像素变换在 `src/graphwar_plane.rs`（`plane.rs` 只剩 `pub use` 再导出）；**掩膜仍在 `plane.rs`** | `grep -n '已搬走' src/plane.rs` |
> | `server.rs` | **已拆（2026-11-26 T30）**：只剩 `on_tick_request` 薄封装（转调 `graphwar_tick_handler::tick_at`）+ `pub use crate::graphwar_server_connection_handler::{on_new_connection, to_wire, RoomState};` | `grep -n 'fn on_tick_request\|pub use crate::graphwar_server_connection_handler' src/server.rs` |
> | `graphwar_function_evolutionator.rs` | **未拆**：`FunctionSlot` `:773` / `SoldierFunctions` `:795` / `SoldierEvolver` `:884` 仍在文件内 | `grep -nE 'pub struct (FunctionSlot\|SoldierFunctions\|SoldierEvolver)' src/graphwar_function_evolutionator.rs` |
> | `graphwar_replay_player.rs` | **未拆**：`ReplayPlayer` 在 `:660`；文件读取已归 `graphwar_replay_reader.rs` | `grep -n 'pub struct ReplayPlayer' src/graphwar_replay_player.rs` |
> | `graphwar_shot_calculator/settle.rs` / `graphwar_level_generator/tables.rs` | **不拆**（按主题/按数据切，见上表理由） | — |
> | `graphwar_level_manager.rs` | **未拆**：`campaign_control` 那份已落地但旧副本未删（两侧由 `table_matches_level_manager_copy` 钉住） | `grep -n 'fn table_matches_level_manager_copy' tests/campaign_data.rs` |
> | `graphwar_play_screen_control.rs` | **已拆（2026-11-26）**：`ShotLifecycle`（GSM §6）与 `LevelRules` 家族（GSM §7，T24）现在都在 `src/graphwar_game_state_manager.rs`；本文件留指针注释 + 一条 `pub use` 再导出 | `grep -n 'pub struct ShotLifecycle\|pub struct LevelRules' src/graphwar_game_state_manager.rs` |

> ⚖️ **判不清 / 不在本任务允许清单的（并列保留，给协调者裁；不改、不猜）**
>
> 1. **§17.1 的 33 行 + §17.2 的 10 行「`未实现` / `—`」**（上方 2026-11-08 审计块写的「44 行」是那时全表的
>    §17.1 34 + §17.2 10；现在 33 + 10 = **43**，差 1 行是 `graphwar_texture_loader.rs` —— 它按矩阵属
>    `scope=other`，只在 §17.2 出现）：这些模块的文件**现在全部存在**
>    （规则：模块名 = `src/<模块名>.rs`，逐行验证用 §17.5 第 1 条），但**状态词没有逐行改**——
>    把「未实现」改成「一一对应 / 部分」是**结构判断**（要逐模块判"有没有别的东西混进来"），
>    不是"抄文件是否存在"。⇒ 现值一律看 §17 开头的 📌 口径块与 `docs/149`（生成物）。
>    **✅ 2026-11-26 处置（T22 / `task-19`）**：状态词已逐行改完，但改的是**证据档位**（`docs/coverage-matrix.tsv` 的 `status` 列：`观测` 42 / `逐位` 1）——
>    那一步是"抄生成物"，不是上面说的"结构判断"，所以不需要逐模块判"有没有别的东西混进来"。
>    **结构判断仍未做**：「我们的文件」列还是 `—`、「依据」列还是旧原文 ⇒ 原样保留，仍归协调者裁。
> 2. **`tools/coverage_matrix.py` 有 3 处 `ours_file` 指旧文件**：`graphwar_function_manager.rs` →
>    `src/game.rs`（`:435`）、`graphwar_obstacle_manager.rs` → `src/plane.rs`（`:484`）、
>    `graphwar_plane_pos_manager.rs` → `src/plane.rs`（`:492`），而三个同名文件都已存在
>    ⇒ 生成物与 `src/` 在这 3 行上不一致。工具是禁区，**未改**。
> 3. **`docs/149` §0 的生成文案自相矛盾**：表头写「58 个 `graphwar_*.rs`」、同表模块数是 **62**
>    （同一根因：`tools/coverage_matrix.py` 里那条打印标签写死了 `58`，旁边打印的模块数却是算出来的）。生成物**不要手改**。
> 4. **`AGENTS.md` 两处仍写「58 个 `graphwar_*.rs` + 12 个非 `graphwar_` 游戏模块」**（§0 铁律 4、
>    「目录」一节；现值 **62 + 16 = 78**）。该文件不在本任务的允许清单里。
> 5. **两个 src 文件头过期**：`src/graphwar_function_manager.rs` / `src/graphwar_obstacle_manager.rs`
>    仍写「`src/lib.rs` 在禁区，本文件用 `#[path]` 从 `_scaffold::root_wiring` 挂进 crate」，
>    而 `src/lib.rs:149/150` 已经是 `pub mod graphwar_function_manager;` / `pub mod graphwar_obstacle_manager;`。
> 6. **`src/graphwar_campaign_control.rs:34` 点名的 `save_cluster_matches_level_manager_copy`** 全库零命中
>    （`tests/campaign_data.rs` 里只有 `table_matches_level_manager_copy`）—— 要么测试没写、要么被更名。

> ✅ **2026-11-26 逐条处置**（本机主线；改完的状态如下 —— 上面 6 条原文保留以便对照）
>
> | 原第几条 | 处置 | 复验 |
> |---|---|---|
> | 2 | **已修**：`tools/coverage_matrix.py` 三处 `ours_file` 指向已存在的同名文件（`graphwar_function_manager.rs` / `graphwar_obstacle_manager.rs` / `graphwar_plane_pos_manager.rs`），生成物重跑 | `python3 tools/coverage_matrix.py --check` → OK |
> | 3 | **已修**：脚本里 9 处写死的 `58` 改成 `graphwar_prefixed()` **算出来**（口径：58 = **有同名文件的** `scope=graphwar` 模块数，≠ `ls src/graphwar_*.rs` 的 59 —— 多的那个是 `graphwar_texture_loader.rs`，矩阵里 `scope=other`） | 同上；`docs/149` §0 不再自相矛盾 |
> | 4 | **已修**：`AGENTS.md` §0 铁律 4 + 「目录」一节 → **78 = 62 + 16**，并注明旧读数「58 + 12」作废 | `grep -n "58 个" AGENTS.md` |
> | 5 | **已修**：`src/graphwar_function_manager.rs` / `src/graphwar_obstacle_manager.rs` 的文件头 → "已由 `src/lib.rs` 直接 `pub mod`，旧描述过期" | `sed -n '145,152p' src/lib.rs` |
> | 6 | **已修**：`tests/campaign_data.rs` 新增 `save_cluster_matches_level_manager_copy` —— 两份 `campaign.save` 实现在 **17 个样本 × 全组合**上逐项相等（`parse_level_key` / `decode_save` / `encode_save` / `save_action` / `save_level` / `refresh_index`） | `cargo test --offline --test campaign_data` → **14 passed / 0 failed** |
>
> 剩下 **1（状态词没有逐行改）** 仍未做：那是**结构判断**（要逐模块判"有没有别的东西混进来"），
> 不是"抄文件是否存在"，保持原样。

### 17.5 自查（改完必须重跑）

```bash
# 1) 本表"我们的文件"列里的每个路径都必须真的存在（改名漏一处就报）
awk -F'|' '/^\| `?src\// {print $2"|"$3}' docs/02-module-map.md \
  | grep -o 'src/[A-Za-z0-9_/.-]*\.rs' | sort -u \
  | while read -r p; do [ -e "$p" ] || echo "MISSING $p"; done

# 2) 旧的我方文件名必须清零（`_scaffold/` 内的新路径、以及本节自身的说明除外）
grep -rInE 'src/(api|broker|capi|diffconv|gdext|gdext_class|protocol|replay_inflate|replaydiff|
rng|ai_explain|turn|aigen|play_control|life|path|tick|replay|shot|settle|levelgen|levelgen_tables|
function/mod|function/to_text)\.rs' --include='*.md' --include='*.rs' --include='*.py' \
  --include='*.toml' --include='*.gd' . | grep -v 'src/_scaffold/' | grep -v 'docs/02-module-map.md'

# 3) §17.1/§17.2 两张表的模块名必须覆盖 `coverage-matrix.tsv` 的全部 82 个模块（差集必须为空）
awk -F'\t' '$1!="module" && $1!~/^#/{print $1}' docs/coverage-matrix.tsv | sort > /tmp/all.txt
sed -n '/^## 17\./,/^## 18\./p' docs/02-module-map.md \
  | grep -o '^| `[a-z0-9_]*\.rs`（' | sed 's/^| `//; s/`（.*//' | sort -u > /tmp/doc.txt
comm -23 /tmp/all.txt /tmp/doc.txt
```

> 第 1 条是**真检查**：表里写了 `src/xxx.rs` 而文件不在，就说明改名没改完。
> 第 2 条只查**旧的我方文件名**（`graphwar_*.rs` 这类**原版名**会合法地出现在文档里，不能一刀切）。
> 第 3 条查**漏登记**：矩阵里有、本节两张表里没有 = 该模块在映射表里查不到（差集必须为空）。
> 那 43 行「`未实现` / `—`」：状态词已在 2026-11-26（T22 / `task-19`）按 `docs/coverage-matrix.tsv` 的 `status` 逐行改成 `逐位`/`观测`；「我们的文件」列的 `—` 与「依据」列仍冻结，为什么，见 §17.4 末尾「判不清」第 1 条的处置段。
> 改完还要跑 `cargo build --offline` / `cargo test --offline` /
> `python3 tools/coverage_matrix.py --check`（见 §17.6 与 `docs/149`）。

### 17.6 本轮改了什么（一句话）

1. **14 个文件**用 `git mv` 改成原版名（`git log --follow` 全部能追到搬动之前）：
   * 8 个整文件 1:1 改名：`turn` / `aigen` / `play_control` / `life` / `path` / `tick` / `replay` / `serverloop`；
   * 6 个"一个原版文件、我方两份"：主文件用原版名，第二份进同名目录
     （`graphwar_shot_calculator/settle.rs`、`graphwar_level_generator/tables.rs`、`math_function/to_text.rs`）；
2. **11 个**我方自造模块移进 `src/_scaffold/`（外加 `mod.rs` 与 `README.md`，那里写明"这些不是原版的东西"）；
3. 混装的 5 个文件（`events` / `game` / `plane` / `server` / `turnstate`）**原地不动**，登记在 §17.4；
4. `polish_notation_converter.rs` 的对应关系按锚点**更正**（旧矩阵把 `to_text.rs` 记在它名下）。
5. 全仓库的 `src/<旧名>.rs` 引用（文档 / `client/**.gd` / 代码注释 / `tools/coverage_matrix.py` 的映射）
   一并改完，并用 §17.5 的两条命令自查过。


### 17.7 文件**内部**的函数顺序：有证据了（2026-11-26，任务 T34 / `task-31`；只追加，不改上面任何事实列）

本节 §17.1–§17.6 判的是**文件级**归属。2026-11-26 起多了一条此前没用过的证据：
`panic::Location` 的 **line 是源码行号**，同一文件里两个函数的行号一比就是它们**在原版文件里的先后**。
台账在 `fixtures/file_structure.tsv`（239 行「同锚组」/ 21 个原版文件 / 292 个 funcstart），
判据先写死再跑（`fixtures/file_structure_plan.txt`），完整说明见 **`docs/06` §84**。三条要记住的：

1. **我方有 8 处函数顺序与原版不同**（`docs/06` §84.4 有全表，全部可复核）：集中在
   `src/graphwar_game_client.rs`（`tick` / `on_command`）、`src/graphwar_turn_manager.rs`
   （`set_turn_mode` / `set_turn` / `send_all_info_events`）、`src/graphwar_function_input.rs`
   （`move_caret_left`）、`src/graphwar_computer_player_manager.rs`
   （`handle_turn_info_event` / `handle_entity_removed_event`）。
   **本轮不重排**：21 个文件里只有 4 个有 ≥2 个可用的相邻对，定不了绝对位置；理由见 `docs/06` §84.6。
2. **`funcstart` ≠ 源码函数**（`docs/06` §84.8 第 2 条）：宏展开 / 泛型单态化 / 多函数共享内联
   panic 点，这三种来源的 `Location` **完全一样**，只能合成"同锚组"、标 `定序=否`。
   ⇒ 本节与 `docs/coverage-matrix.tsv` 里按 funcstart 计的 `orig_funcs` 对这类文件是**上界**
   （例：`weak_caller.rs` 记 39 个可归属函数，实际只有 2 行锚点、行号零分辨力）。
3. **我方方法名与原版大面积不同**：原版 292 个 funcstart 里 **184** 个有 v2 真名，其中 **122 个
   （66.3%）**的 method 名在我方 `src/` 里 **不存在**（不是"在别的文件"，是根本没有同名函数）。
   这是"函数边界 1:1"离得还远的直接读数，
   比模块级的 `coverage-matrix` 读数严格得多 ⇒ 下一轮该做的是**按 v2 真名改名/拆分**，
   而不是继续加证据轴（`docs/06` §84.9 建议 1）。



### 17.8 `graphwar_level_manager` 的 **22 个外层函数边界**（2026-11-26，任务 T48 / `task-46`；只追加）

> 背景：`docs/06` §87 的函数级审计把 `level_manager` 列为**绝对缺口最大**的模块（31/40）。
> 根因不是"没写"，而是**写法错了**：原版有 21 个 `GraphwarLevelManager::setup_level_N`
> + 1 个分派 `setup_level`，我方把它们**压成了一张 `SETUPS` 数据表 + 一个 `level_setup(index)`**
> ⇒ 整族函数边界消失。本节只登记**边界的那部分证据**，不重复 §17.1 的归属结论。

**硬结论（口径 ELF vaddr，逐条可复算，台账 `fixtures/level_setup_anchors.tsv`）**：

| 类别 | 条数 | 判据 |
|---|---|---|
| **有自己的 `.eh_frame` FDE 的独立函数** | **13** | 关卡 4/5/6/7/8/9/14/15/16/17/18/19/20；入口 `0x49f510` / `0x4a04d0` / `0x4a1310` / `0x4a2430` / `0x4a33f0` / `0x4a43a0` / `0x4a6980` / `0x4a78f0` / `0x4a8860` / `0x4a94c0` / `0x4aa640` / `0x4ab500` / `0x4ac440`；由 `setup_level` 用 **`jmp` 尾跳**进入 |
| **体内联进 `setup_level`（`0x499740`）** | **8** | 关卡 0/1/2/3/10/11/12/13；臂起点 `0x499957` / `0x49a3f2` / `0x49af3c` / `0x49bb63` / `0x499e1e` / `0x49a924` / `0x49b472` / `0x49bf41` |
| 分派函数 | 1 | `setup_level`，`0x499740`，FDE `0x499740..0x49e56a`（20010 B） |

**"21 个都在"的计数证据**：`call 0x466d20`（`GraphwarLevelGenerator::generate_level_custom`，
关卡开场驱动）在整段代码里**恰好 21 条** —— 8 条落在 `setup_level` 的 8 个臂区间内、
13 条各在 13 个独立函数体内。这条比"形状相似"硬：少一个函数就少一条。

**每个函数的源行区间**（`panic::Location` 反推；这是 §17.7 那条方法的第二次落地）：
`setup_level_0` 121–169、`_1` 190–239、`_2` 258–332、`_3` 352–390、`_4` 409–483、`_5` 501–561、
`_6` 581–671、`_7` 689–763、`_8` 782–861、`_9` 879–939、`_10` 959–1039、`_11` 1057–1120、
`_12` 1139–1204、`_13` 1223–1302、`_14` 1320–1383、`_15` 1403–1466、`_16` 1488–1537、
`_17` 1555–1646、`_18` 1664–1725、`_19` 1744–1806、`_20` 1826–1888。
⇒ 原版该文件**至少 1888 行**，与 §17.7 末尾那条下界一致（独立复算，同值）。

**每关的公共形状**（对 21 关逐关核对过）：5~7 次 `modules.get_module::<T>()`
（`0x46a490` Player / `0x46a770` Soldier / `0x46abc0` Mode / `0x46ad30` PlanePos / `0x46b740` Turn /
`0x46b8b0` Team / `0x46be70` GameState / `0x46c150` Target，映射见 §22.3）→ **1 次 `call 0x466d20`**。
只有第 11 / 14 / 15 关调 `0x462d20`（`GraphwarTurnManager::set_turn_mode`）—— 11 / 14 正是
`TurnMode::SimultaneousTurns` 的两关，与 `LEVELS` 的模式字节**同向**（旁证，不是新结论）。

**落码形态**：`src/graphwar_level_manager.rs` 的 `impl GraphwarLevelManager` 下 22 个
`const fn`（每个函数体第一行写 `vaddr`），`SETUPS` 的每一格改成这些函数的调用（**数据只有一个来源**），
`level_setup(index)` 签名不变。`GraphwarLevelManager` 的**字段集仍未知**（无偏移/尺寸证据）⇒ 不建模字段。

⚠️ 本节只管**边界**。「那 8~10 次设置调用的操作数含义」仍然**未定**（§17.4 已有登记），
本轮没有新证据，不重复也不改。
### 17.8 就地更正（T49，2026-11-26）：`_scaffold` 里 4 处"装着原版方法体"的已搬回同名模块（**只追加，不改上面的既有行**）

`AGENTS.md` §4「文件名就是证据」在 T36 审计（`docs/06` §86.4）里被量化成"`src/_scaffold/` 装了
一半生产函数"。本轮（T49 / `task-45`）搬了前 4 处，**§17.1 表里那 4 行的事实列本轮不动**（列仍写着
旧状态，因为改写要逐行核对），差异以本小节为准：

| 模块（§17.1 行） | §17.1 表里现在写的 | T49 之后 |
|---|---|---|
| `graphwar_obstacle_manager.rs`（8/10） | "`src/plane.rs`（掩膜）+ `graphwar_obstacle_manager.rs`（80 B 布局）" | **行为层已落码进本模块**：`ObstacleTable` 的 7 个方法（`new 0x3f2360` / `add 0x3f17a0` / `is_obstacle 0x3f15b0` / `queue_destroy 0x3f20f0` / `destroy 0x3f1b30` / `clear 0x3f19a0` / `handle_tick 0x3f1d30`）；掩膜光栅化仍复用 `plane::rasterize`（`0x3f11e0` 的逐行对照版） |
| `graphwar_function_manager.rs`（7/12） | "只放 32 B 布局" | **行为层已落码进本模块**：`FunctionTable` 的 6 个方法（`0x455b60/0x455e30/0x4565f0/0x456810/0x456b80/0x456df0`），且三个 `set_*` 按指令补上了发事件（tag 35/36/37） |
| `graphwar_event_handler.rs`（2/4） | "`0x3d3630` 仍无独立函数体（泵在 `_scaffold`）" | **已落码**：`GraphwarEventHandler::{subscribe_to_event 0x3d38f0, process_events 0x3d3630}`；`_scaffold::root_wiring::KernelBus` 只剩薄转发 |
| `graphwar_remote_event_handler.rs`（3/171） | "0 个函数体（只有证据行）" | **派发层已落码**：`WireEvent`（30 个线上变体）+ `dispatch`（逐事件落到哪个 manager，主锚 `0x3dee00`）+ 6 个 `parse_*` + `is_bot_skin`；`_scaffold/net_events_class.rs` 只剩 GDExtension 外壳（40 个 `#[func]`，原版没有） |

台账（预注册）`fixtures/scaffold_migration_plan.tsv`；判别依据、逐条指令证据、门槛读数与遗留见
**`docs/06` §97**。`_scaffold` 生产函数同口径复算 **1191 → 1150**（§86 的 1163 是审计时读数）。


## 18. 权威名字清单：未 strip 符号表（2026-11）

> ⚠️ **2026-11-07 补充：本节那张表来自 2024-07-30 版（x86-64），但它不是唯一来源，也不是最权威的来源。**
> 实际上**有两份构建都没 strip**：
>
> | 来源 | 版本 | 架构 | 用途 |
> |---|---|---|---|
> | `.reference/steam/2024-07-30/` | 旧 | **x86-64**（与目标同架构） | 本节这张表就是它跑出来的（当时手上只有这份同架构文件） |
> | `.reference/steam/android-2.0.60/` | **2.0.60（与逆向目标同版本）** | arm64 | **对"与目标版是否一致"这个问题，它更权威** |
>
> 两者都有完整 `.symtab`。判断某模块名/函数名在 **2.0.60** 里是否还叫这个，
> **优先看 Android 那份**，2024 那份只作交叉验证；两版不一致时以 **Android** 为准并记录差异。
> 例：`button_manager` 2024 有 9 个符号、Android 2.0.60 有 10 个。

> **本节是全仓库唯一一处「名字有物证」的地方。**
> §1–§17 的模块名、函数名，全都是从 `.rodata` 里残留的 `src/<mod>.rs` 字面量**反推**的；
> 本节的名字来自**符号表本身**。

### 18.0 一句话

2026 年的三个版本都被 `strip` 了，只剩 `.dynsym`；但 **2024-07-30 首发周那一版没 strip**，
带完整 `.symtab`（**13,086** 个 `FUNC`，其中 **1,315** 个名字里含 `graphwar`）。
它直接给出 **78 个模块、165 个类型、290 个源码级方法名**，并把我们标着「完全未知」的
**22 个模块解出 21 个真身**（只剩 `graphwar_crash_reporter` 不在里面——见 §18.7 第 2 条）。

三个立刻可用的结论：

| 我们现在写的 | 物证给出的真名 |
|---|---|
| 采样器 `0x3c2530`（"语义已知、名字未知"） | 名字确是 `GraphwarPathCalculator::calculate_paths`，**但它不在 `0x3c2530`**——§20 把这个名字锚到 **`0x467530`**；`0x3c2530` 全函数体 **0 个 Location 引用**，用锚点无法定名（仍是 `未知`）。**补充（`docs/151` §2.5，观测）**：它**零 `call rel32`**，唯一入口是 `.data.rel.ro` 的函数指针槽 **`0x9bac98`**（`R_X86_64_RELATIVE` addend = `0x3c2530`），全库只有 2 处使用：`0x3c30c1`（在 `0x3c2bc0` 体内）与 `0x3e2d35`（在 `0x3e2830` 体内）⇒ 复查任何"采样器没被调用"的结论前，先看这个槽 |
| 开火结算 `0x3c2bc0`（12 KB，"没有逐条还原"） | `GraphwarShotCalculator::calculate_shot_results` —— §20 已用 **11 个双向唯一锚**把它**落到地址上**（`观测`），不再只是名字级推断 |
| `SETUPS[21]`（`docs/10` 从数据表反推的 21 关） | `setup_level_0` … `setup_level_20`（21 个，一个不多一个不少） |



### 18.1 物证、口径、以及这条路能走通的边界

| 项 | 值 | 档位 |
|---|---|---|
| 二进制 | `.reference/steam/2024-07-30/libgraphwarrust.so`，sha256 `6eee7bb855d7fc46f6c9e9bb90bb233100b157e10b27c06c8fb9ba07e510db29` | `观测` |
| 符号表 | `.symtab` 段 `0x08bd88` 字节 / 23,715 条 / `FUNC` **13,086** 条 | `观测` |
| 名字编码 | 全部是 Rust **legacy** mangling（`_ZN…17h<16hex>E`）；**一个 `_R`（v0）都没有** | `观测` |
| 名字解出的方式 | `readelf -sW` 取 `FUNC` 行 → `c++filt --format rust` 一次性解 13,086 条 | `观测` |
| 这些名字对 **2.0.60** 也成立 | 两年间 `src/*.rs` 文件名只差 1 个增 1 个删（§18.7），推断源码改动集中在函数体而非改名 | **`推断`** |
| 本节的地址 | **一律是 2024 版的 ELF 虚地址，禁止挪用到 2.0.60**（两版 `.text` 差 40 万字节） | — |

**能跨版本复用的只有两样东西**，其余都作废：

1. **名字**（模块 / 类型 / 方法）；
2. **`src/<file>.rs:LINE:COL`**——它来自 `panic::Location`，是**源码坐标**，与机器码地址无关。

> ⚠️ 这正是本节比 §17 硬的地方：§17 只能靠"`.rodata` 里有没有 `src/graphwar_x.rs` 这个串"
> 判断模块存在；本节既有符号名、又有 `Location` 源坐标，两条独立证据链可以互相对账（§18.2）。

**符号分类**（后面所有统计都按这个口径）：

| 类 | 定义 | 例 | 数量 |
|---|---|---|---|
| `direct` | 名字**以** `graphwarrust::` 开头 | `graphwarrust::graphwar_shot_calculator::GraphwarShotCalculator::calculate_shot_results` | **692** |
| `impl` | 以 `<…graphwarrust::…>` 开头 = 给游戏类型做的 trait impl | `<graphwarrust::graphwar_plane::GraphwarPlane as …IControl>::draw` | **253** |
| `generic` | std 的泛型单态化，只是**提到**了游戏类型 | `core::ptr::drop_in_place<…TickEvent…>` | **370** |

`generic` 那 370 条**不是**游戏代码，不能算进度；但它们把 165 个类型名露出来了（§18.3 的「类型」列）。
`impl` 那 253 条里有一大半是 gdext 样板（`__register_methods`、`__virtual_call`、`class_name`），
**只有 `IControl::draw` / `INode::ready` / `ILineEdit::process` 这类虚函数才是原版真写过的方法**。



### 18.2 总量与交叉验证（这两个数字互相独立）


#### 总量

* 含 `graphwar` 的 `FUNC` 符号：**1315** 个（direct 692 / impl 253 / generic 370）
* 模块：**78**；类型：**165**；非样板方法名（去重）：**290**
* `panic::Location` 结构体：**5015**；其中游戏自己的 `src/*.rs` 文件 **70** 个
* 能配上 Location 锚的函数：**2747**

**交叉验证**：692 个 direct 函数里 433 个带 `src/*.rs` 锚；其中 **426** 个的「符号名模块段」正好等于某个锚点文件的 stem（98.4%）。不一致的 7 个全是泛型/内联复用（见 §18.6）。

第二段交叉验证值得单独说：`direct` 符号的**名字里的模块段**，与它体内 `panic::Location`
给出的**源文件 stem**，在 **433 个带锚的函数上一致 426 个（98.4%）**。
两条证据链互相独立（一条来自 mangling、一条来自 `.data.rel.ro` 的重定位），
所以本节的模块名可以当**权威**用。**7 个不一致的全是泛型/内联复用**，逐个如下——
它们不是错误，是「这个函数为多个模块的代码做同一件事」：

| 符号的模块段 | 锚点落在 | 个数 | 解释（`推断`） |
|---|---|---|---|
| `graphwar_backend` | `graphwar_game_client.rs` | 4 | `GraphwarBackend` 的 `start_*` / `stop_*` 被 `GraphwarGameClient` 内联 |
| `graphwar_play_screen_control` | `weak_caller.rs` | 1 | `WeakCaller` 是泛型，闭包落在 `weak_caller.rs:11–17` |
| `graphwar_target_manager` | `weak_caller.rs` | 1 | 同上 |
| `graphwar_lan_vbox` | `graphwar_root_node.rs` | 1 | `GraphwarLanVBox` 的 `update_game_list` 被 `root_node` 内联 |



### 18.3 A. 权威模块清单


读法：**「函数」= `.symtab` 里 `graphwarrust::<模块>::…` 的 `FUNC` 条数**（含 `panic_cold_explicit`
与闭包，是"编译出来的函数个数"，**不是**原版源码里的方法个数）；**「方法」= 去掉样板与闭包后的
源码级名字个数**。
**「行范围」= 该模块自己的函数体内 `Location` 锚在 `src/<模块>.rs` 上的最小–最大行 + 锚点个数**
——这是**原版该文件长度的一个硬下界**（例如 `graphwar_level_manager.rs` 至少 1,888 行）。
最后两列是 gdext/第三方 trait 的 impl：有 `IControl`/`INode`/`IVBoxContainer` 才是 Godot 类，
与 §16.2 那 12 个类清单可以逐条对。


#### A. 权威模块清单（78 个模块；其中 76 个有自己的函数）

| 模块 | 函数 | 类型 | 方法 | `src/<模块>.rs` 行范围（锚点） | gdext trait impl |
|---|---|---|---|---|---|
| `axis_drawer` | 3 | `AxisDrawer` | 0 | 13–31（3） | `IControl`, `GodotClass`, `ImplementsGodotVirtual` |
| `backtracer` | 1 | — | 1 | — | — |
| `button_manager` | 2 | `ButtonManager` | 1 | 29–29（1） | — |
| `effect_drawer` | 6 | `EffectData`, `EffectDrawer` | 3 | 28–469（4） | `IControl`, `GodotClass`, `ImplementsGodotVirtual` |
| `entity_drawer` | 10 | `EntityDrawer` | 7 | 38–513（10） | `IControl`, `GodotClass`, `ImplementsGodotApi`, `ImplementsGodotVirtual` |
| `function_button_manager` | 3 | `FunctionButtonManager` | 2 | 28–33（3） | — |
| `function_drawer` | 7 | `FunctionDrawer` | 7 | 45–45（1） | — |
| `function_history_recorder` | 4 | `FunctionData`, `FunctionHistoryRecorder` | 2 | 66–78（3） | — |
| `function_token` | 1 | `FunctionToken` | 1 | — | — |
| `graphwar_ad_switch` | 3 | `GraphwarAdSwitch` | 0 | 7–45（3） | `ImplementsGodotApi`, `ImplementsGodotVirtual` |
| `graphwar_audio_control` | 15 | `EffectAudioData`, `FunctionAudioData`, `GraphwarAudioControl` | 8 | 168–472（15） | — |
| `graphwar_backend` | 20 | `GraphwarBackend` | 19 | 77–352（12） | — |
| `graphwar_button` | 5 | `GraphwarButton` | 2 | 14–109（3） | `IButton`, `GodotClass`, `ImplementsGodotApi`, `ImplementsGodotExports`, `ImplementsGodotVirtual` |
| `graphwar_campaign_control` | 4 | `GraphwarCampaignControl` | 4 | 94–94（1） | — |
| `graphwar_client_connection_handler` | 11 | `ConnectionState`, `GraphwarClientConnectionHandler` | 7 | 65–255（12） | — |
| `graphwar_color_manager` | 8 | `GraphwarColor`, `GraphwarColorManager` | 5 | 46–134（6） | `Visitor` |
| `graphwar_computer_player_manager` | 11 | `BotData`, `GraphwarComputerPlayerManager`, `SoldierBotData`, `ThreadData` | 6 | 84–369（28） | — |
| `graphwar_draw_util` | 2 | `GraphwarDrawUtil` | 2 | 28–33（4） | — |
| `graphwar_effect_manager` | 3 | `EffectType`, `GraphwarEffectManager` | 2 | 64–104（3） | `Visitor` |
| `graphwar_entity_effect_manager` | 6 | `GraphwarEntityEffectManager` | 3 | 35–77（3） | — |
| `graphwar_event` | 2 | 73 个（见下） | 2 | — | `Clone`, `Visitor` |
| `graphwar_event_handler` | 3 | `GraphwarEventHandler` | 3 | 396–458（4） | — |
| `graphwar_event_queue` | 2 | `GraphwarEventQueue` | 2 | — | — |
| `graphwar_function_evolutionator` | 1 | `FunctionResult`, `GraphwarFunctionEvolutionator` | 1 | 306–331（5） | — |
| `graphwar_function_input` | 15 | `GraphwarFunctionInput` | 12 | 23–413（23） | `ILineEdit`, `GodotClass`, `ImplementsGodotApi`, `ImplementsGodotVirtual` |
| `graphwar_function_manager` | 10 | `FunctionState`, `GraphwarFunctionData`, `GraphwarFunctionManager` | 8 | 152–213（12） | — |
| `graphwar_game_client` | 13 | `GraphwarGameClient` | 12 | 51–239（72） | — |
| `graphwar_game_info` | 0 | `GameInfo` | 0 | — | `Visitor` |
| `graphwar_game_recorder` | 4 | `EventInfo`, `GraphwarGameRecorder` | 3 | 107–163（6） | `Visitor` |
| `graphwar_game_server` | 6 | `GameServerData`, `GraphwarGameServer`, `RxTxData` | 5 | 149–356（71） | — |
| `graphwar_game_state_manager` | 45 | `GraphwarGameResult`, `GraphwarGameState`, `GraphwarGameStateManager` | 30 | 117–1171（202） | `Visitor` |
| `graphwar_graphics_manager` | 9 | `GraphwarGraphicsManager` | 6 | 38–108（8） | — |
| `graphwar_lan_broadcaster_v6` | 5 | `GraphwarLanBroadcasterV6`, `LanGameInfoInt` | 5 | 36–138（5） | — |
| `graphwar_lan_vbox` | 5 | `GraphwarLanVBox` | 1 | 28–135（4） | `IVBoxContainer`, `ImplementsGodotVirtual` |
| `graphwar_level_generator` | 6 | `GraphwarLevelGenerator` | 4 | 49–261（26） | — |
| `graphwar_level_manager` | 50 | `GraphwarLevelManager`, `LevelData` | 19 | 121–1888（590） | — |
| `graphwar_life_manager` | 14 | `GraphwarLifeData`, `GraphwarLifeManager` | 9 | 76–175（12） | — |
| `graphwar_lobby_control` | 4 | `GraphwarLobbyControl` | 2 | — | — |
| `graphwar_local_player_manager` | 10 | `GraphwarLocalPlayerManager` | 4 | 76–146（15） | — |
| `graphwar_logger` | 1 | `GraphwarLogger` | 1 | — | — |
| `graphwar_long_press_animation` | 5 | `GraphwarLongPressAnimation` | 2 | 10–31（3） | `IControl`, `GodotClass`, `ImplementsGodotVirtual` |
| `graphwar_mode_manager` | 3 | `AxisMode`, `FunctionMode`, `GraphwarModeManager`, `TimeMode` | 2 | 132–134（3） | `Visitor` |
| `graphwar_module_container` | 66 | `GraphwarModuleContainer` | 3 | 30–30（19） | — |
| `graphwar_name_manager` | 7 | `GraphwarNameManager` | 4 | 34–79（4） | — |
| `graphwar_nodes` | 31 | `GraphwarNodes` | 3 | 8–8（26） | — |
| `graphwar_obstacle_manager` | 10 | `GraphwarObstacleData`, `GraphwarObstacleManager` | 8 | 89–295（13） | — |
| `graphwar_path_calculator` | 1 | `GraphwarPathCalculator` | 1 | 45–105（9） | — |
| `graphwar_plane` | 8 | `GraphwarPlane` | 4 | 33–178（4） | `IControl`, `GodotClass`, `ImplementsGodotApi`, `ImplementsGodotVirtual` |
| `graphwar_plane_pos_manager` | 9 | `GraphwarPlanePosData`, `GraphwarPlanePosManager` | 6 | 81–144（8） | — |
| `graphwar_play_screen_control` | 13 | `GraphwarPlayScreenControl` | 12 | 71–625（59） | — |
| `graphwar_player_config` | 8 | `GraphwarPlayerConfig` | 8 | — | — |
| `graphwar_player_manager` | 6 | `GraphwarPlayerManager` | 3 | 36–124（4） | — |
| `graphwar_player_screen_control` | 10 | `GraphwarPlayerScreenControl` | 7 | 118–271（9） | — |
| `graphwar_rank_manager` | 7 | `GraphwarRankManager` | 4 | 33–83（4） | — |
| `graphwar_remote_event_handler` | 3 | `GraphwarRemoteEventHandler` | 3 | 134–869（167） | — |
| `graphwar_replay_control` | 3 | `GraphwarReplayScreenControl`, `ReplayEntryInfo` | 2 | 95–197（8） | — |
| `graphwar_replay_player` | 9 | `GraphwarReplayPlayer` | 9 | 78–256（18） | — |
| `graphwar_replay_reader` | 2 | `GraphwarReplayReader` | 2 | — | — |
| `graphwar_root_node` | 13 | `GraphwarRootNode` | 10 | 66–1060（102） | `INode`, `GodotClass`, `ImplementsGodotApi`, `ImplementsGodotVirtual` |
| `graphwar_server_broker_handler` | 5 | `GraphwarServerBrokerHandler` | 5 | 75–114（4） | — |
| `graphwar_server_connection_handler` | 11 | `GraphwarServerConnectionHandler` | 5 | 49–306（14） | — |
| `graphwar_setup_control` | 18 | `GraphwarSetupControl` | 11 | 46–609（33） | `IControl`, `GodotClass`, `ImplementsGodotApi`, `ImplementsGodotVirtual` |
| `graphwar_shot_calculator` | 4 | `FunctionResult`, `GraphwarShotCalculator`, `GraphwarShotResult` | 4 | 181–419（12） | — |
| `graphwar_soldier_manager` | 7 | `GraphwarSoldierManager` | 4 | 35–105（3） | — |
| `graphwar_stream_buffer` | 2 | `GraphwarStreamBuffer` | 2 | 24–24（1） | — |
| `graphwar_target_manager` | 4 | `GraphwarTargetManager` | 2 | 35–84（3） | — |
| `graphwar_team_manager` | 10 | `GraphwarTeam`, `GraphwarTeamData`, `GraphwarTeamManager` | 7 | 63–139（10） | `Visitor` |
| `graphwar_texture_loader` | 6 | `GraphwarTextureLoader` | 6 | 145–145（1） | — |
| `graphwar_tick_handler` | 6 | `GraphwarTickHandler` | 5 | 42–125（4） | — |
| `graphwar_turn_manager` | 18 | `GraphwarTurnData`, `GraphwarTurnManager`, `TurnHolder`, `TurnMode` | 13 | 80–428（45） | `Visitor` |
| `graphwar_video_writer` | 3 | `GraphwarVideoWriter` | 3 | 60–153（4） | — |
| `math_function` | 10 | `FunctionRandomizer`, `MathFunction` | 10 | 52–454（8） | — |
| `obstacle_drawer` | 1 | `ObstacleDrawer` | 1 | 51–128（7） | — |
| `player_showcase` | 4 | `PlayerShowcase` | 1 | 9–37（5） | `IControl`, `GodotClass`, `ImplementsGodotApi`, `ImplementsGodotVirtual` |
| `polish_notation_converter` | 1 | `PolishNotationConverter` | 1 | 36–116（2） | — |
| `server_broker_request_connection` | 1 | `ServerBrokerRequestConnectionClient` | 1 | — | — |
| `time_probe` | 0 | `TimeProbe` | 0 | — | — |
| `weak_caller` | 37 | `WeakCaller` | 2 | 11–17（37） | — |

**没有一个自己的函数**（只在 impl / 泛型实参里露面）的模块：`graphwar_game_info`, `time_probe`

##### `graphwar_event` 的 73 个类型（符号表原样）

`AddObstacleEvent`, `AddSoldierRequestEvent`, `AxisModeChangeRequestEvent`, `AxisModeInfoEvent`
`BotAddedEvent`, `ChangeTeamRequestEvent`, `ChatMessageEvent`, `ChatMessageRequestEvent`
`ClearObstaclesEvent`, `ColorInfoEvent`, `ConnectedToServerEvent`, `ConnectionRemovedEvent`
`DestroyObstacleEvent`, `EffectInfoEvent`, `EndOfTurnInfoEvent`, `EntityEffectInfoEvent`
`EntityRemovedEvent`, `FaceGraphicsInfoEvent`, `FaceGraphicsRequestEvent`, `FunctionActiveEvent`
`FunctionFireEvent`, `FunctionFireRequestEvent`, `FunctionInfoEvent`, `FunctionModeChangeRequestEvent`
`FunctionModeInfoEvent`, `FunctionPointsEvent`, `FunctionUpdateRequestEvent`, `FunctionsCalculatedEvent`
`GameHeartbeatEvent`, `GameInfoEvent`, `GameNameInfoEvent`, `GameNameRequestEvent`
`GameRemovedEvent`, `GameStartRequestEvent`, `GameStateInfoEvent`, `GraphwarEvent`
`HatGraphicsInfoEvent`, `HatGraphicsRequestEvent`, `LifeInfoEvent`, `LifeQueuedDeathEvent`
`LockInfoEvent`, `LockRequestEvent`, `NameInfoEvent`, `NameRequestEvent`
`NewBotRequestEvent`, `NewConnectionEvent`, `NewConnectionRequestEvent`, `NewPlayerRequestEvent`
`PlayerInfoEvent`, `PosInfoEvent`, `QueueDestroyObstacleEvent`, `RankInfoEvent`
`RankRequestEvent`, `RemovePlayerRequestEvent`, `RemoveSoldierRequestEvent`, `RemoveTeamEvent`
`SkinGraphicsInfoEvent`, `SkinGraphicsRequestEvent`, `SoldierInfoEvent`, `SubscribeEvent`
`TargetInfoEvent`, `TeamInfoEvent`, `TickEvent`, `TickReplyEvent`
`TickRequestEvent`, `TimeModeChangeRequestEvent`, `TimeModeInfoEvent`, `TurnCountInfoEvent`
`TurnInfoEvent`, `TurnLimitInfoEvent`, `TurnModeChangeRequestEvent`, `TurnModeInfoEvent`
`VersionInfoEvent`

> **和 §16.2 的 12 个类对账**：符号表里带 Godot 基类 impl 的正好是
> `AxisDrawer` / `EntityDrawer` / `EffectDrawer` / `PlayerShowcase` /
> `GraphwarButton` / `GraphwarFunctionInput` / `GraphwarLanVBox` / `GraphwarLongPressAnimation` /
> `GraphwarPlane` / `GraphwarRootNode` / `GraphwarSetupControl` —— **11 个**。
> 第 12 个 `GraphwarAdSwitch` 在符号表里只剩 `ImplementsGodotApi` / `ImplementsGodotVirtual`，
> `GodotClass::class_name` 没被编出来（没用到就被消掉了）⇒ §16.2 的 12 个**没有被推翻**，
> 只是符号表这一侧只能看到 11 个（`观测` + 已知的消解规则）。


### 18.4 B. 与我们现有认知对照


> 口径：「我们记录」= `docs/02` §17 的两张表 ∪ `docs/coverage-matrix.tsv` 的模块列
> （后者多一个 `weak_caller`，见下面「分类要改的」）。


#### 与现有认知对照

* 符号表（`graphwarrust::` 直系函数）：**76** 个模块
* 只靠泛型实参/impl 露面的模块：**2** 个（`graphwar_game_info`, `time_probe`）
* `docs/02` §17 记录：**70** 个；`docs/coverage-matrix.tsv`：**71** 个；其中标 `未知` 的 **22** 个

##### 对得上的（70 个，名字逐一相同）

`axis_drawer`, `button_manager`, `effect_drawer`, `entity_drawer`, `function_button_manager`, `function_drawer`, `function_history_recorder`, `graphwar_ad_switch`, `graphwar_audio_control`, `graphwar_backend`, `graphwar_button`, `graphwar_campaign_control`, `graphwar_client_connection_handler`, `graphwar_color_manager`, `graphwar_computer_player_manager`, `graphwar_draw_util`, `graphwar_effect_manager`, `graphwar_entity_effect_manager`, `graphwar_event`, `graphwar_event_handler`, `graphwar_function_evolutionator`, `graphwar_function_input`, `graphwar_function_manager`, `graphwar_game_client`, `graphwar_game_recorder`, `graphwar_game_server`, `graphwar_game_state_manager`, `graphwar_graphics_manager`, `graphwar_lan_broadcaster_v6`, `graphwar_lan_vbox`, `graphwar_level_generator`, `graphwar_level_manager`, `graphwar_life_manager`, `graphwar_lobby_control`, `graphwar_local_player_manager`, `graphwar_logger`, `graphwar_long_press_animation`, `graphwar_mode_manager`, `graphwar_module_container`, `graphwar_name_manager`, `graphwar_nodes`, `graphwar_obstacle_manager`, `graphwar_path_calculator`, `graphwar_plane`, `graphwar_plane_pos_manager`, `graphwar_play_screen_control`, `graphwar_player_manager`, `graphwar_player_screen_control`, `graphwar_rank_manager`, `graphwar_remote_event_handler`, `graphwar_replay_control`, `graphwar_replay_player`, `graphwar_root_node`, `graphwar_server_broker_handler`, `graphwar_server_connection_handler`, `graphwar_setup_control`, `graphwar_shot_calculator`, `graphwar_soldier_manager`, `graphwar_target_manager`, `graphwar_team_manager`, `graphwar_texture_loader`, `graphwar_tick_handler`, `graphwar_turn_manager`, `graphwar_video_writer`, `math_function`, `obstacle_drawer`, `player_showcase`, `polish_notation_converter`, `server_broker_request_connection`, `weak_caller`

##### 我们记录了、2024 版符号表里没有（1 个）

`graphwar_crash_reporter`

##### 新发现的模块（6 个，我们完全没记录）

* `graphwar_player_config`（8 个函数）类型 `GraphwarPlayerConfig`；方法 `load`, `lock`, `new`, `save`, `set_face`, `set_hat`, `set_skin`, `unlock`
* `graphwar_event_queue`（2 个函数）类型 `GraphwarEventQueue`；方法 `add_event`, `send_buffer`
* `graphwar_replay_reader`（2 个函数）类型 `GraphwarReplayReader`；方法 `load_game`, `load_games`
* `graphwar_stream_buffer`（2 个函数）类型 `GraphwarStreamBuffer`；方法 `read_event`, `write_event`
* `backtracer`（1 个函数）类型 —；方法 `handle_interrupt`
* `function_token`（1 个函数）类型 `FunctionToken`；方法 `new`

##### 分类要改的

* `weak_caller` 在 `coverage-matrix.tsv` 里被记成 `scope=dep`（第三方依赖），但符号路径是 `graphwarrust::weak_caller::…` ⇒ 它**在 graphwarrust crate 里**，是本仓库自己的一个模块（37 个函数）。内容仍是 `WeakCaller` 这类通用工具，但它不是外部 crate。

##### 22 个「完全未知」模块，这次解出真名的

| 模块 | 符号表里的真身 | 函数数 | 方法（节选） |
|---|---|---|---|
| `button_manager` | `ButtonManager` | 2 | `find_buttons`, `new` |
| `function_button_manager` | `FunctionButtonManager` | 3 | `find_buttons`, `new` |
| `function_drawer` | `FunctionDrawer` | 7 | `clear_functions`, `draw`, `remove_function`, `set_z_index`, `update_function`, `update_function_fade`, `update_transform` |
| `function_history_recorder` | `FunctionHistoryRecorder` | 4 | `handle_function_fire_event`, `new`, `subscribe_to_events_event_handler` |
| `graphwar_button` | `GraphwarButton` | 5 | `button_down`, `pressed`, `process`, `ready` |
| `graphwar_computer_player_manager` | `GraphwarComputerPlayerManager` | 11 | `add_computer_player`, `computer_function_thread`, `handle_entity_removed_event`, `handle_tick`, `handle_turn_info_event`, `new`, `subscribe_to_events_event_handler` |
| `graphwar_crash_reporter` | **符号表里完全没有** | 0 | — |
| `graphwar_effect_manager` | `GraphwarEffectManager` | 3 | `deserialize`, `new`, `subscribe_to_events_event_handler`, `tick`, `visit_str` |
| `graphwar_entity_effect_manager` | `GraphwarEntityEffectManager` | 6 | `handle_entity_removed_event`, `new`, `send_all_info_events`, `subscribe_to_events_event_handler` |
| `graphwar_game_recorder` | `GraphwarGameRecorder` | 4 | `new`, `save_event`, `save_game`, `subscribe_to_events` |
| `graphwar_graphics_manager` | `GraphwarGraphicsManager` | 9 | `handle_entity_removed_event`, `new`, `send_all_info_events`, `set_face_graphics`, `set_hat_graphics`, `set_skin_graphics`, `subscribe_to_events_event_handler` |
| `graphwar_lan_vbox` | `GraphwarLanVBox` | 5 | `get_join_address`, `process`, `update_game_list` |
| `graphwar_long_press_animation` | `GraphwarLongPressAnimation` | 5 | `draw`, `process`, `ready`, `start`, `stop` |
| `graphwar_player_manager` | `GraphwarPlayerManager` | 6 | `handle_entity_removed_event`, `new`, `send_all_info_events`, `subscribe_to_events_event_handler` |
| `graphwar_player_screen_control` | `GraphwarPlayerScreenControl` | 10 | `face_button_pressed`, `hat_button_pressed`, `insert_button_in_vbox`, `load_faces`, `load_hats`, `load_skins`, `skin_button_pressed`, `unlock` … |
| `graphwar_soldier_manager` | `GraphwarSoldierManager` | 7 | `get_soldiers_from_owner`, `handle_entity_removed_event`, `new`, `send_all_info_events`, `subscribe_to_events_event_handler` |
| `graphwar_team_manager` | `GraphwarTeamManager` | 10 | `add_to_team`, `deserialize`, `get_most_empty_team`, `get_team`, `handle_entity_removed_event`, `new`, `remove_from_team`, `send_all_info_events` … |
| `graphwar_texture_loader` | `GraphwarTextureLoader` | 6 | `get_chat_texture`, `get_face_texture`, `get_hat_texture`, `get_skin_texture`, `get_time_mode_texture`, `new` |
| `graphwar_video_writer` | `GraphwarVideoWriter` | 3 | `add_frame`, `new`, `write_video` |
| `obstacle_drawer` | `ObstacleDrawer` | 1 | `update` |
| `player_showcase` | `PlayerShowcase` | 4 | `draw`, `on_text_change`, `process`, `ready` |
| `server_broker_request_connection` | `ServerBrokerRequestConnectionClient` | 1 | `process` |

**22 个未知模块里，21 个在符号表里有自己的函数。**

**怎么读这张表**：22 个「未知」里 21 个解出来了，但这**不等于**它们被复原了——
本节给的是**名字**，不是**行为**。按 `AGENTS.md` §0 的口径，
`docs/coverage-matrix.tsv` 里它们的 `status` 仍然应该是「未做」，
只是「未知」这一档（= 连名字都没有）现在可以说**已经清零**（`graphwar_crash_reporter` 除外）。



### 18.5 C. 方法名清单（原版源码级函数名）


> 这是本节最有用的部分：它把「`0x516510` 语义未知」换成
> 「`GraphwarTurnManager::next_turn`」这种能直接去找文档、写测试的名字。
> `†` = 只有 `{{closure}}` 符号、外层本体被内联掉的名字（`setup_level_0`…`_4` 就是这种，
> 外层进了 `setup_level` 的分派）。


#### C. 方法名（原版源码级函数名）

> `panic_cold_explicit` / `__register_methods` / `__virtual_call` / `__inner_init` /
> `class_name` / `__register_exports` / serde 的 `expecting` 是 rustc 的冷段 + gdext/serde
> 的样板，**不是**原版源码里的函数名，已剔除。`{{closure}}` 也算不到方法名上。

| 模块 | 方法名（按所属类型分组） |
|---|---|
| `axis_drawer` | `AxisDrawer`: `draw` |
| `backtracer` | `_`: `handle_interrupt` |
| `button_manager` | `ButtonManager`: `find_buttons`<br>`ButtonManager`: `new`† |
| `effect_drawer` | `EffectData`: `new`<br>`EffectDrawer`: `draw`, `effect_info_event`, `process`, `ready`, `step_effect` |
| `entity_drawer` | `EntityDrawer`: `draw`, `draw_offset_triangle`, `get_entity_face_sprite`, `get_entity_hat_sprite`, `get_entity_name_label`, `get_entity_skin_sprite`, `init`, `process`, `ready`, `update_name_label`, `update_sprite` |
| `function_button_manager` | `FunctionButtonManager`: `find_buttons`, `new` |
| `function_drawer` | `FunctionDrawer`: `clear_functions`, `draw`, `remove_function`, `set_z_index`, `update_function`, `update_function_fade`, `update_transform` |
| `function_history_recorder` | `FunctionHistoryRecorder`: `handle_function_fire_event`, `new`<br>`FunctionHistoryRecorder`: `subscribe_to_events_event_handler`† |
| `function_token` | `FunctionToken`: `new` |
| `graphwar_audio_control` | `EffectAudioData`: `new`<br>`GraphwarAudioControl`: `effect_info_event`, `entity_removed_event`, `game_state_event`, `new`, `process`, `set_muted`, `soldier_info_event`, `update_muted`<br>`GraphwarAudioControl`: `subscribe_to_events`† |
| `graphwar_backend` | `GraphwarBackend`: `button_pressed`, `get_next_clip_checkpoint`, `new`, `process`, `resubscribe_to_events`, `set_game_name`, `setup_level`, `start_client_to_local_server`, `start_client_to_remote_server`, `start_client_to_replay`, `start_lan_broadcaster`, `start_server`, `start_server_broker_handler`, `stop_client`, `stop_lan_broadcaster`, `stop_server`, `stop_server_broker_handler`, `subscribe_to_event`, `subscribe_to_event_with_id` |
| `graphwar_button` | `GraphwarButton`: `button_down`, `pressed`, `process`, `ready` |
| `graphwar_campaign_control` | `GraphwarCampaignControl`: `get_current_level`, `get_level_as_int`, `save_current_level`, `show_hide_campaign_levels` |
| `graphwar_client_connection_handler` | `GraphwarClientConnectionHandler`: `connect`, `disconnect`, `forward_event`, `get_connection_state`, `handle_connected_to_server`, `new`, `tick`<br>`GraphwarClientConnectionHandler`: `subscribe_to_events_event_handler`† |
| `graphwar_color_manager` | `GraphwarColor`: `serialize`<br>`GraphwarColorManager`: `add_team_color`, `handle_entity_removed_event`, `init_team_colors`, `new`, `send_all_info_events`<br>`GraphwarColorManager`: `subscribe_to_events_event_handler`† |
| `graphwar_computer_player_manager` | `GraphwarComputerPlayerManager`: `add_computer_player`, `computer_function_thread`, `handle_entity_removed_event`, `handle_tick`, `handle_turn_info_event`, `new`<br>`GraphwarComputerPlayerManager`: `subscribe_to_events_event_handler`† |
| `graphwar_draw_util` | `GraphwarDrawUtil`: `get_team_overview`, `set_plane_transform` |
| `graphwar_effect_manager` | `EffectType`: `deserialize`, `visit_str`<br>`GraphwarEffectManager`: `new`, `tick`<br>`GraphwarEffectManager`: `subscribe_to_events_event_handler`† |
| `graphwar_entity_effect_manager` | `GraphwarEntityEffectManager`: `handle_entity_removed_event`, `new`, `send_all_info_events`<br>`GraphwarEntityEffectManager`: `subscribe_to_events_event_handler`† |
| `graphwar_event` | `EffectInfoEvent`: `visit_str`<br>`FunctionInfoEvent`: `clone`<br>`GraphwarEvent`: `clone`, `deserialize`, `serialize`, `visit_str`<br>`VersionInfoEvent`: `clone` |
| `graphwar_event_handler` | `GraphwarEventHandler`: `get_event_discriminant`, `process_events`, `subscribe_to_event` |
| `graphwar_event_queue` | `GraphwarEventQueue`: `add_event`, `send_buffer` |
| `graphwar_function_evolutionator` | `GraphwarFunctionEvolutionator`: `score_function` |
| `graphwar_function_input` | `GraphwarFunctionInput`: `clear`, `delete_chars_at_caret`, `delete_token_after_caret`, `delete_token_at_caret`, `force_update_cb`, `insert_text_at_caret`, `move_caret_end`, `move_caret_home`, `move_caret_left`, `move_caret_right`, `process`, `ready`, `substr`, `update_sizes` |
| `graphwar_function_manager` | `GraphwarFunctionData`: `get_function`, `get_function_fade_on_tick`, `set_function`<br>`GraphwarFunctionManager`: `get_active_functions_on_tick`, `get_active_functions_on_tick_no_fade`, `get_function`, `get_function_text`, `set_function`, `set_function_active_tick`, `set_function_points` |
| `graphwar_game_client` | `GraphwarGameClient`: `connect`, `disconnect`, `fire_function`, `get_module`, `new`, `process`, `request_add_bot`, `request_lock_change`, `send_chat_message`, `tick`, `update_function`, `wait_for_players` |
| `graphwar_game_info` | `GameInfo`: `serialize`, `visit_str` |
| `graphwar_game_recorder` | `GraphwarGameRecorder`: `new`, `save_event`, `save_game`<br>`GraphwarGameRecorder`: `subscribe_to_events`† |
| `graphwar_game_server` | `GraphwarGameServer`: `get_server_port`, `new`, `start`, `stop`<br>`_`: `game_server_thread`<br>`GameServerData`: `subscribe_to_room_info_updates`† |
| `graphwar_game_state_manager` | `GraphwarGameState`: `deserialize`, `serialize`, `visit_str`<br>`GraphwarGameStateManager`: `add_soldier_to_player`, `add_target`, `execute_results`, `fire_functions`, `get_alive_teams`, `handle_chat_message`, `handle_connection_removed_event`, `handle_entity_removed_event`, `handle_function_points`, `handle_graphics_info`, `handle_new_connection_event`, `handle_tick`, `new`, `remove_all_players`, `remove_soldier_from_player`, `request_axis_mode_change`, `request_change_team`, `request_fire_function`, `request_function_mode_change`, `request_new_player`, `request_time_mode_change`, `request_turn_mode_change`, `request_update_function`, `set_all_alive`, `set_name`, `set_player_num_soldiers`, `set_state`, `set_turn_limit`, `setup_and_start_game`, `start_game`<br>`GraphwarGameStateManager`: `queue_end_turn_trigger`†<br>`GraphwarGameStateManager`: `subscribe_to_events_event_handler`† |
| `graphwar_graphics_manager` | `GraphwarGraphicsManager`: `handle_entity_removed_event`, `new`, `send_all_info_events`, `set_face_graphics`, `set_hat_graphics`, `set_skin_graphics`<br>`GraphwarGraphicsManager`: `subscribe_to_events_event_handler`† |
| `graphwar_lan_broadcaster_v6` | `GraphwarLanBroadcasterV6`: `get_game_info`, `new`, `process`, `set_room_info`, `start` |
| `graphwar_lan_vbox` | `GraphwarLanVBox`: `get_join_address`, `process`<br>`GraphwarLanVBox`: `update_game_list`† |
| `graphwar_level_generator` | `GraphwarLevelGenerator`: `generate_level`, `generate_level_custom`, `generate_terrain`, `place_entity` |
| `graphwar_level_manager` | `GraphwarLevelManager`: `get_level_data`, `new`, `setup_level`, `setup_level_10`, `setup_level_11`, `setup_level_12`, `setup_level_13`, `setup_level_14`, `setup_level_15`, `setup_level_16`, `setup_level_17`, `setup_level_18`, `setup_level_19`, `setup_level_20`, `setup_level_5`, `setup_level_6`, `setup_level_7`, `setup_level_8`, `setup_level_9`<br>`GraphwarLevelManager`: `setup_level_0`†<br>`GraphwarLevelManager`: `setup_level_1`†<br>`GraphwarLevelManager`: `setup_level_2`†<br>`GraphwarLevelManager`: `setup_level_3`†<br>`GraphwarLevelManager`: `setup_level_4`† |
| `graphwar_life_manager` | `GraphwarLifeManager`: `get_alive`, `get_all_entities`, `get_death_tick`, `handle_entity_removed_event`, `handle_tick_event`, `new`, `send_all_info_events`, `set_alive`, `set_queued_death`<br>`GraphwarLifeManager`: `subscribe_to_events_event_handler`† |
| `graphwar_lobby_control` | `GraphwarLobbyControl`: `show_global_button`, `show_local_button`<br>`GraphwarLobbyControl`: `new`† |
| `graphwar_local_player_manager` | `GraphwarLocalPlayerManager`: `handle_connected_to_server`, `handle_entity_removed_event`, `handle_player_info`, `new`<br>`GraphwarLocalPlayerManager`: `subscribe_to_events_event_handler`† |
| `graphwar_logger` | `GraphwarLogger`: `log` |
| `graphwar_long_press_animation` | `GraphwarLongPressAnimation`: `draw`, `process`, `ready`, `start`, `stop` |
| `graphwar_mode_manager` | `AxisMode`: `deserialize`, `visit_str`<br>`FunctionMode`: `deserialize`<br>`GraphwarModeManager`: `new`, `send_all_info_events`<br>`TimeMode`: `deserialize`, `serialize`, `visit_str`<br>`GraphwarModeManager`: `subscribe_to_events_event_handler`† |
| `graphwar_module_container` | `GraphwarModuleContainer`: `add_module`, `get_module`, `get_module_wk` |
| `graphwar_name_manager` | `GraphwarNameManager`: `handle_entity_removed_event`, `new`, `send_all_info_events`, `set_name`<br>`GraphwarNameManager`: `subscribe_to_events_event_handler`† |
| `graphwar_nodes` | `GraphwarNodes`: `get_node_by_name`, `get_node_by_name_rec`, `get_node_by_type_rec` |
| `graphwar_obstacle_manager` | `GraphwarObstacleData`: `draw_circle`<br>`GraphwarObstacleManager`: `add_obstacle`, `clear_obstacles`, `destroy_obstacle`, `handle_tick_event`, `is_obstacle`, `new`, `queue_destroy_obstacle` |
| `graphwar_path_calculator` | `GraphwarPathCalculator`: `calculate_paths` |
| `graphwar_plane` | `GraphwarPlane`: `clear_state`, `draw`, `init`, `obstacle_partial_update_event`, `on_resized`, `process`, `ready`, `update_entities` |
| `graphwar_plane_pos_manager` | `GraphwarPlanePosManager`: `get_all_positions`, `get_position`, `handle_entity_removed_event`, `new`, `send_all_info_events`, `set_position`<br>`GraphwarPlanePosManager`: `subscribe_to_events_event_handler`† |
| `graphwar_play_screen_control` | `GraphwarPlayScreenControl`: `add_player_victory_icon`, `add_tie_icon`, `append_debug_text`, `append_function_entry`, `clear_state`, `disable_replay_buttons`, `enable_replay_buttons`, `new`, `process`, `update_end_game_pop_up`, `update_names_button_texture`, `update_view_function_button_texture` |
| `graphwar_player_config` | `GraphwarPlayerConfig`: `load`, `lock`, `new`, `save`, `set_face`, `set_hat`, `set_skin`, `unlock` |
| `graphwar_player_manager` | `GraphwarPlayerManager`: `handle_entity_removed_event`, `new`, `send_all_info_events`<br>`GraphwarPlayerManager`: `subscribe_to_events_event_handler`† |
| `graphwar_player_screen_control` | `GraphwarPlayerScreenControl`: `face_button_pressed`, `hat_button_pressed`, `insert_button_in_vbox`, `skin_button_pressed`, `unlock`, `update_buttons_background`, `update_buttons_background_in_vbox`<br>`GraphwarPlayerScreenControl`: `load_faces`†<br>`GraphwarPlayerScreenControl`: `load_hats`†<br>`GraphwarPlayerScreenControl`: `load_skins`† |
| `graphwar_rank_manager` | `GraphwarRankManager`: `handle_entity_removed_event`, `new`, `send_all_info_events`, `set_rank`<br>`GraphwarRankManager`: `subscribe_to_events_event_handler`† |
| `graphwar_remote_event_handler` | `GraphwarRemoteEventHandler`: `handle_client_remote_event`, `handle_server_remote_event`, `is_leader` |
| `graphwar_replay_control` | `GraphwarReplayScreenControl`: `process`, `update`<br>`GraphwarReplayScreenControl`: `update_replay_list`† |
| `graphwar_replay_player` | `GraphwarReplayPlayer`: `go_to_first_checkpoint`, `go_to_next_checkpoint`, `go_to_previous_checkpoint`, `inject_events`, `is_paused`, `new`, `pause`, `process`, `toggle_pause` |
| `graphwar_replay_reader` | `GraphwarReplayReader`: `load_game`, `load_games` |
| `graphwar_root_node` | `GraphwarRootNode`: `check_save_level`, `get_media_storage_path`, `init`, `log`, `process`, `process_button_pressed`, `process_replay_button_pressed`, `purchase_confirmed`, `purchase_denied`, `purchase_pending`, `ready`, `show_pop_up`, `show_screen` |
| `graphwar_server_broker_handler` | `GraphwarServerBrokerHandler`: `get_game_info`, `new`, `process`, `process_events`, `stop` |
| `graphwar_server_connection_handler` | `GraphwarServerConnectionHandler`: `forward_connection_specific_event`, `forward_event`, `handle_connection_removed_event`, `new`, `tick`<br>`GraphwarServerConnectionHandler`: `subscribe_to_events_event_handler`† |
| `graphwar_setup_control` | `GraphwarSetupControl`: `clear_state`, `connect_entry_buttons`, `enable_play_chat_button`, `force_title_update`, `init`, `is_leader_local`, `on_chat_submitted`, `on_text_change`, `on_visibility_change`, `process`, `ready`, `update_name`, `update_rank`, `update_soldiers` |
| `graphwar_shot_calculator` | `GraphwarShotCalculator`: `calculate_corrected_function`, `calculate_function`, `calculate_function_offset_str`, `calculate_shot_results` |
| `graphwar_soldier_manager` | `GraphwarSoldierManager`: `get_soldiers_from_owner`, `handle_entity_removed_event`, `new`, `send_all_info_events`<br>`GraphwarSoldierManager`: `subscribe_to_events_event_handler`† |
| `graphwar_stream_buffer` | `GraphwarStreamBuffer`: `read_event`, `write_event` |
| `graphwar_target_manager` | `GraphwarTargetManager`: `handle_entity_removed_event`, `new`<br>`GraphwarTargetManager`: `subscribe_to_events_event_handler`† |
| `graphwar_team_manager` | `GraphwarTeam`: `deserialize`<br>`GraphwarTeamManager`: `add_to_team`, `get_most_empty_team`, `get_team`, `handle_entity_removed_event`, `new`, `remove_from_team`, `send_all_info_events`<br>`GraphwarTeamManager`: `subscribe_to_events_event_handler`† |
| `graphwar_texture_loader` | `GraphwarTextureLoader`: `get_chat_texture`, `get_face_texture`, `get_hat_texture`, `get_skin_texture`, `get_time_mode_texture`, `new` |
| `graphwar_tick_handler` | `GraphwarTickHandler`: `get_fractional_tick`, `get_time_to_tick`, `handle_connected_to_server_event`, `new`, `tick` |
| `graphwar_turn_manager` | `GraphwarTurnData`: `get_current_turn_players`, `get_current_turn_soldiers`<br>`GraphwarTurnManager`: `get_current_turn_players`, `get_current_turn_soldiers`, `get_end_of_turn_tick`, `get_turn_mode`, `handle_entity_removed_event`, `initialize_turns`, `is_on_turn`, `new`, `next_turn`, `send_all_info_events`, `set_end_of_turn_tick`, `set_turn`, `set_turn_mode`<br>`TurnMode`: `deserialize`<br>`GraphwarTurnManager`: `subscribe_to_events_event_handler`† |
| `graphwar_video_writer` | `GraphwarVideoWriter`: `add_frame`, `new`, `write_video` |
| `math_function` | `FunctionRandomizer`: `adjust_tokens`, `create_random_region`, `mutate_fine_tune`, `mutate_function`<br>`MathFunction`: `evaluate_recursive`, `evaluate_token`, `new`, `remove_offset`, `simplify_recursive`, `to_string_recursive` |
| `obstacle_drawer` | `ObstacleDrawer`: `update` |
| `player_showcase` | `PlayerShowcase`: `draw`, `on_text_change`, `process`, `ready` |
| `polish_notation_converter` | `PolishNotationConverter`: `reorder_recursive` |
| `server_broker_request_connection` | `ServerBrokerRequestConnectionClient`: `process` |
| `weak_caller` | `WeakCaller`: `call`, `call_0` |

<sub>† 只有 `{{closure}}` 符号、外层本体被内联掉的名字——名字本身仍是存在的证据。</sub>
### 18.6 「符号名 ↔ `src/文件.rs:行:列`」的桥（最硬的一条证据）

`panic::Location` 在 `.data.rel.ro` 里是 24 字节：`{file.ptr, file.len, line:u32, col:u32}`。
槽位 0 被 `R_X86_64_RELATIVE` 占着（addend 就是串地址），**槽位 +8 就是 len**——
按 len 取出来的字节必须全 ASCII 且以 `.rs` 结尾，这就是自校验。
本次在 2024 版上解出 **5,015 个 Location 结构体**，覆盖 **70 个 `src/*.rs`**（与 §16.2/§17 的 70 个吻合）。

把「函数体里 `lea` 到哪个 Location」与「`.symtab` 里的符号名」一交叉，就得到下面这种一行行可核对的桥：

| 符号（原版真名） | `panic::Location` 锚点 | 函数字节数 |
|---|---|---|
| `GraphwarPathCalculator::calculate_paths` | `graphwar_path_calculator.rs:45:108`, `49:38`, `59:108`, `60:113`, `65:45`, `66:48`, `86:37`, `86:70`, `105:71`（9 个） | 5,351 |
| `GraphwarShotCalculator::calculate_shot_results` | `graphwar_shot_calculator.rs:181:59` … `419:47`（12 个）+ `graphwar_obstacle_manager.rs:89:28` | 10,726 |
| `MathFunction::new` | `math_function.rs:75:10` | 3,177 |
| `MathFunction::to_string_recursive` | `math_function.rs:285:28` | 5,454 |
| `FunctionRandomizer::mutate_fine_tune` | `math_function.rs:452:44`, `454:44` | 2,322 |
| `GraphwarClientConnectionHandler::forward_event` | `graphwar_client_connection_handler.rs:255:67` | 425 |

> **这张表的最强之处是它和旧结论对得上。**
> `docs/03` 早就从 **2026 版**里读出「解析器 `0x4ed670` 的 panic 锚是 `math_function.rs:75`」，
> [`docs/archive/119`](archive/119-token-to-text.md) §4.6 读出「`0x4ec160` 的 panic 分支引 `math_function.rs:285:28`」。
> 现在 2024 版的符号表把这两个函数的**名字**给出来了：
> `MathFunction::new` 对应 `:75:10`，`MathFunction::to_string_recursive` 对应 `:285:28`。
> **两条完全独立的路径（2026 反汇编 vs 2024 符号表）落到同一对 `(文件, 行)` 上**
> ⇒ ① 2024 与 2026 的源码布局在这两个函数上**没变**（`观测`）；
> ⇒ ② 本节这套解析方法自身是对的（不是自洽，是交叉命中）。

**每个模块的源文件行跨度**（已并入 §18.3 的「行范围」列）用来做还原的**下限检查**：
把我们写的 `graphwar_root_node.rs` 和"原版至少 1,060 行、`GraphwarRootNode` 有 10 个方法"对一下，
就知道还差多少。最长的几个文件：`graphwar_level_manager.rs` ≥ **1,888** 行、
`graphwar_root_node.rs` ≥ **1,060**、`graphwar_game_state_manager.rs` ≥ **1,171**、
`graphwar_remote_event_handler.rs` ≥ **869**、`graphwar_setup_control.rs` ≥ **609**、
`graphwar_play_screen_control.rs` ≥ **625**。
⚠ 这只是**下界**：没有 panic 的代码不会留下 Location，所以真实行数只会更多（`推断`）。



### 18.7 本轮顺带确证 / 纠正的 10 件事

| # | 结论 | 依据 | 档位 | 影响 |
|---|---|---|---|---|
| 1 | `weak_caller` **不是第三方依赖**，是 `graphwarrust` crate 自己的模块（`graphwarrust::weak_caller::WeakCaller`，37 个函数、2 个方法 `call`/`call_0`、锚 `weak_caller.rs:11–17`） | 符号路径 | `观测` | `docs/coverage-matrix.tsv` 把它记成 `scope=dep`，应改成 `graphwar` 域的普通模块（内容仍是泛型工具，但归属变了） |
| 2 | `graphwar_crash_reporter` **在 2024 版里完全不存在**：0 个符号、`src/graphwar_crash_reporter.rs` 串 0 处 | 全 `FUNC` 名字搜索 + `strings` | `观测` | 它在 2026 版有 **8 处**同名串 ⇒ 该模块是**两年间新增的**（`推断`：无法排除"2024 有但被整模块内联掉"，但连一个符号都没有，可能性很低） |
| 3 | `graphwar_stream_buffer`（`read_event` / `write_event`）**2024 版有**，而 2026 版的 `src/*.rs` 串里没有它 | 符号表 + 两版 `strings` 差集 | `观测`/`推断` | 可能被删或并入 `graphwar_event_queue`（`推断`，缺 2026 侧证据） |
| 4 | `GameInfo` 在**独立的** `graphwar_game_info` 模块（`GameInfo` 有 `serialize` impl） | 符号路径 `graphwarrust::graphwar_game_info::GameInfo` | `观测` | §17.1 把 `GameInfo` 记在 `graphwar_event.rs` 名下，应改为 `graphwar_game_info.rs` |
| 5 | `FunctionRandomizer`（`adjust_tokens` / `mutate_function` / `mutate_fine_tune` / `create_random_region`）在 **`math_function` 模块**里，锚 `math_function.rs:452:44` | 符号路径 + Location | `观测` | `docs/AI`/§17.2 把"token 级随机化"记在 `graphwar_function_evolutionator` 下；实际那个模块只有 `score_function` 一个方法（1 个 direct 函数）。分工要重划 |
| 6 | `graphwar_level_manager` 有 `setup_level_0` … `setup_level_20`，**正好 21 个** | 符号名（`_0`…`_4` 只剩闭包，本体被内联） | `观测` | 与 `docs/10` 从数据表反推的 `SETUPS[21]` **互相印证**（两条独立证据） |
| 7 | `graphwar_event` 有 **72 个变体** + `GraphwarEvent` 本体 = 73 个类型 | 符号名 | `观测` | 与 [`docs/archive/114`](archive/114-event-tags.md) 的「72 个具名变体」**逐个数量相同**（本轮只对了数量，没逐个对名字——那是一件值得单独做的事） |
| 8 | `graphwar_replay_player` 有 `go_to_first_checkpoint` / `go_to_next_checkpoint` / `go_to_previous_checkpoint` / `inject_events` / `is_paused` / `pause` / `toggle_pause` / `process` / `new` = **9 个方法** | 符号名 | `观测` | §17.4 说「播放时钟是我们为了让客户端能播而设计的，原版没有对应函数」—— **这句在 2024 版上被推翻了**：`GraphwarReplayPlayer` 本身就是个带动画时钟的对象，有 `pause` / `toggle_pause` / `is_paused` 和三个 checkpoint 跳转。我方 `ReplayPlayer` 应改成按这 9 个名字组织（2.0.60 是否同名属 `推断`，但同一文件里同名方法大概率没改） |
| 9 | `graphwar_shot_calculator` 的 4 个方法是 `calculate_function` / `calculate_corrected_function` / `calculate_function_offset_str` / `calculate_shot_results` | 符号名 | `观测` | "修正"（`docs/05` 的 `c = y0 − f(±x0)`）是**独立方法** `calculate_corrected_function`；"`_offset_str`"说明还有一条生成函数文本的路径 |
| 10 | 本仓库最长的原版源文件是 `graphwar_level_manager.rs`（≥1,888 行），不是 `graphwar_root_node.rs` | Location 行跨度 | `观测`（下界） | 排工时的优先级应该按行数×函数数，不是按 `docs/149` 的 anchors 排序 |

**还有 3 条"没说成"的**（防止把本节读得过硬）：

* `graphwar_module_container` 有 **66 个** direct 函数、但只有 3 个方法名（`add_module`/`get_module`/`get_module_wk`）——
  这是 gdext 的泛型单态化：每注册一个模块就编一份。**它不说明原版有 66 个函数**（`观测` + `推断`）。
* `graphwar_nodes` 31 / `graphwar_plane_pos_manager` 9 / `graphwar_local_player_manager` 10 —— 同理，
  泛型实例的个数 ≠ 源码里的函数个数。
* `graphwar_client_connection_handler` 有 11 个 direct 函数但 7 个方法名，差的那 4 个是
  `panic_cold_explicit` ×1 与 `subscribe_to_events_event_handler::{{closure}}` ×3。



### 18.8 这条路**做不到**什么（写清楚，免得下一轮重复试）

1. **拿不到函数体。** 符号表只有名字 + 地址 + 大小。`0x516510` 干什么，还得靠反汇编。
2. **拿不到 2.0.60 的地址。** 本节的每个 `0x…` 都是 2024 版的；两版 `.text` 差 40 万字节，
   连函数顺序都不保证一致。**唯一能用的对照物是名字与 `src/file.rs:LINE`。**
3. **拿不到参数表/返回类型。** legacy mangling 不编码签名（这也是为什么它比 v0 好读但信息更少）。
   想知道 `forward_event(?)` 收什么，还得看反汇编或 `docs/07` 的报文。
4. **拿不到 `impl Trait` / 泛型参数的约束。**
5. **不能证明 2026 版还是这些名字。** 2026 版 stripped，名字无法直接验证；
   间接证据只有「`src/*.rs` 文件名两年只差 1 增 1 删」这一条，属于 `推断`。
6. **不能把 `graphwar_event` 的 72 个变体名直接对上判别值。** 名字有了，但"哪个名字 = 哪个
   `u32` 判别值"仍需 [`docs/archive/114`](archive/114-event-tags.md) 的逐条解 —— 本次**没有**做这个配对（[`docs/archive/114`](archive/114-event-tags.md) 的判别值表不受影响，
   但现在可以拿去和这 72 个名字对齐，是一件明确可做的下一步）。



### 18.9 复跑（一条命令复现本节全部表格）

```bash
# 物证：只有 2024-07-30 那一版有 .symtab，另外三版 stripped
SO=/home/user/MyProject/gw2/.reference/steam/2024-07-30/libgraphwarrust.so
sha256sum "$SO"      # 必须是 6eee7bb855d7fc46f6c9e9bb90bb233100b157e10b27c06c8fb9ba07e510db29
readelf -SW "$SO" | grep symtab        # [28] .symtab SYMTAB … 08bd88

# 本节 §18.2 / §18.3 / §18.4 / §18.5 的四张表（原样贴进来的，未改一个字节）
python3 tools/symtab_dump.py --so "$SO" summary
python3 tools/symtab_dump.py --so "$SO" modules
python3 tools/symtab_dump.py --so "$SO" compare
python3 tools/symtab_dump.py --so "$SO" methods

# §18.7 第 2/3 条（两版 src/*.rs 串的差集）
python3 tools/symtab_dump.py --so "$SO" srcdiff

# 单个模块的方法名 / 锚点（§18.6 那几张表就是这两条的子集）
python3 tools/symtab_dump.py --so "$SO" methods   graphwar_shot_calculator
python3 tools/symtab_dump.py --so "$SO" locations graphwar_shot_calculator
```

`tools/symtab_dump.py` 只依赖 `readelf` / `objdump` / `c++filt`（binutils）与 Python 标准库，
**不依赖 capstone、不依赖 Ghidra、不读上游的 `.pkl`**——所以任何人换一台机器都能重跑。

**本节的两条已知偏差**：
① `c++filt --format rust` 的展开形态随 binutils 版本略有差别（约束语法、`{{closure}}` 的写法），
表里出现 `{{closure}}` 的地方就是这样来的；名字主体不受影响。
② `Location` 结构体的「32 位 line/col」是 `.data.rel.ro` 里的裸数据，本工具只做了
"长度自校验 + 全 ASCII + 以 `.rs` 结尾"三道检查，**没有**逐个核对 ptr 是否真的是某条 `mov len`
配对的起点；所以 `:行:列` 里极少数可能偏，出现"列号大得离谱"（>300）的行时应当复核。

## 19. 版本差分：08-27 → 08-28 那一版改了什么（2026-11）

> **本章所有地址都是 08-28（现网当前版）的 ELF 虚地址**；凡出现 08-27 的地址都会显式标注。
> Ghidra/REA 地址 = 虚地址 + `0x100000`（见 §12.2）。
> 复现工具：`tools/version_diff.py`（整包对比）、`tools/measure.py`（函数口径）、
> `tools/func_refs.py`（一个函数碰了哪些东西）、`tools/sym_refs.py`（谁引用了某个导入符号）、
> `tools/func_diff.py`（单个函数的归一化指令级 diff）。五个都能独立跑，不需要 Ghidra。

### 19.1 一句话结论

**这一版没有"改了 272 字节代码"这回事。** 两版之间 `.text` 的**大小**只差 272 字节，但
**函数布局被整体重排**：同一段代码在两版里位于完全不同的偏移，`.rodata` 的合并串表也被重新
排序。所以"字节差异"在这两版之间基本没有信息量。

真正**离散、无噪声**的差异只有五项（都不受重排影响），全部列在 §19.4。它们的指向是一致的：
**这版多出一条"问一句是不是终端（`isatty`）、刷 stdio 然后 `_exit` 掉"的路径，
并让 clap 错误格式化里的一个新 panic 点变得可达。**

### 19.2 先回答"793 KB 去哪了"：**那不是 section，是死数据**

`08-28` 比 `08-27` 小了 793,016 字节，但**没有任何 section 被删**。逐节给数：

| section | 08-27 | 08-28 | Δ |
|---|---:|---:|---:|
| `.dynsym` | 3,216 | 3,264 | **+48** |
| `.gnu.version` | 268 | 272 | +4 |
| `.hash` | 1,080 | 1,096 | +16 |
| `.dynstr` | 1,689 | 1,702 | **+13** |
| `.rela.dyn` | 588,456 | 590,736 | **+2,280** |
| `.gcc_except_table` | 1,084,616 | 1,084,068 | −548 |
| `.rodata` | 1,124,156 | 1,129,484 | **+5,328** |
| `.eh_frame_hdr` | 107,372 | 107,452 | +80 |
| `.eh_frame` | 725,460 | 723,272 | −2,188 |
| `.text` | 6,107,444 | 6,107,716 | **+272** |
| `.tbss` | 408 | 432 | +24 |
| `.data.rel.ro` | 433,456 | 434,528 | **+1,072** |
| `.got` | 21,832 | 22,048 | +216 |
| `.relro_padding` | 1,440 | 712 | −728（纯对齐填充） |
| `.bss` | 3,248 | 3,264 | +16 |
| 其余 13 节 | — | — | 0 |
| **section 大小之和** | 10,219,824 | 10,225,729 | **+5,905** |

把文件尾也算进来就清楚了（**逐位**，`readelf -SW` 即可复算）：

```
                        e_shoff+28*64    文件长度      无 section 覆盖的尾部
2026-08-27               10,218,976     11,020,912       801,936 字节
2026-08-28               10,227,896     10,227,896             0 字节
```

- 08-28 的文件**正好在 section 表末尾结束**；
- 08-27 在 section 表之后还有 **801,936 字节**，**没有任何 section 覆盖它**，
  也**不在任何 PT_LOAD 里**（最后一个 LOAD 到文件偏移 `0x9be580` 就结束了）；
- 净变化 = −801,936（尾部消失） + 8,920（section 表末尾后移 10,218,976 → 10,227,896）= **−793,016** ✓
  （其中 section 大小之和只 +5,905，剩下 +3,015 是节间对齐填充。）

#### 那 801,936 字节是什么：**是 2024-07-30 那版的尾巴，逐字节相同**

不是"08-27 自己的符号表"。`cmp` 一下就知道：**08-27 的最后 801,936 字节与 2024-07-30 的最后
801,936 字节完全相同**（两个文件长度都是 11,020,912）。这段尾巴由三块组成，都能在 2024-07-30
自己的 section 表里指到：

| 组成 | 2024-07-30 里的位置 | 长度 |
|---|---|---:|
| `.strtab` 的后半段（从文件偏移 `0x9bede0` 起） | `.strtab` @ `0x8f6678`，长 `0x18bb22` | 799,674 |
| `.shstrtab`（内容就是 `.symtab\0.strtab\0.shstrtab\0…`） | @ `0xa8219a`，长 `0x114` | 276 |
| 2024 的 **31 项** section 表 | @ `0xa822b0`，31×64 | 1,984 |
| （两段之间的 2 字节对齐） | | 2 |
| **合计** | | **801,936** |

**自校验**：这段尾巴的**第一个字节是半截字符串**（`5b902aa510eebfE\0anon.eda857…llvm.…`）——
正因为它从 2024 的 `.strtab` 中间（第 820,072 字节处）被截断，所以开头的 mangled 名不完整。
如果它是 08-27 自己的符号表，串表一定会以 `\0` 开头。

**这条结论直接接上 §18**：§18 用的是 2024-07-30 的 `.symtab`/`.strtab`，而 2024 的 `.strtab` 有 **799,674 字节**以**死数据**的形式也躺在 08-19 / 08-27 的尾部，**逐字节相同**。换言之：2026 那三个版里"多出来的那段字节"**不是 2026 自己的符号表**，是 2024 那张名字表的下半截。⇒ 想从 08-27 的尾巴里捞 2026 的函数名是捞不到的；能用仍然只有 §18 那张 2024 的表。

**08-19 也有同样的尾巴**（856,928 字节，结尾同样是 2024 那 1,984 字节的 section 表）。
⇒ 结论（**观测**）：这 793 KB 是**无任何 section/segment 引用的死字节**，删掉它不影响加载；
它的内容是 2024-07-30 那版的残留。**（推断）**最可能是新版本被写在一个 2024 尺寸的缓冲区里、
没有截断；**（未知）**具体是构建工具还是 depot 差分造成的，本仓库无法定论。
但两版各自的 `sha256` 与 SteamDB manifest 记录一致（`39709a20…` / `9a538115…`），
所以**这确实是 Steam 实际发出来的字节**，不是本地复现的产物。

> 顺带纠正一个长期口径：**2026 系列的 `.so` 都没有 `.symtab`/`.strtab` section**
> （section 数 28，没有符号表）。08-19/08-27 那 800 多 KB "多余字节"是**死数据**，
> 不是"还没被 strip 掉的符号表"——它不提供任何可用的函数名。

### 19.3 `.text` 只长 272 字节，但**它不是"改了 272 字节"**

这一节是本章最该记住的一件事。

1. **函数数**（FDE 表，两版同源口径，**逐位**）：08-27 **13,420** → 08-28 **13,430**，**净 +10**。
   （Ghidra 侧的 13,503 含无 `.eh_frame` 的汇编桩，口径不同，见 §12。）
2. **字节层面几乎没有可比性**：08-28 的 `.text` 里只有 **39.9%** 的 64 字节窗口能在 08-27 里找到，
   但两版最长的公共连续片段有 **36,280 字节**，且这些片段的"对角偏移"是**分段的常数**
   （`−21,392` / `−21,440` / `+272` / `+154,864`）。⇒ 代码被**整块搬家**，不是被改写。
3. **把地址抹掉再比就一致了**：把每条指令的**立即数与位移字段清零**（`call rel32`、`[rip±disp]`、
   `[rsp+disp]` 全部抹成 0），08-28 有 **12,969 / 13,430** 个函数的指令流与 08-27 某函数**完全一致**。
   也就是说 96.6% 的函数"一个字都没改，只是换了地址"。
4. **剩下的"不一致"也不能直接当改动数**——做了对照实验：

| 对比 | 函数数变化 | U_B（new 独有形态） | U_A（old 独有形态） |
|---|---:|---:|---:|
| 08-28 vs 08-28（自比） | 0 | **0** | **0** |
| 08-19 → 08-27（普通版本推进） | +77 | **450** | **327** |
| **08-27 → 08-28（本版）** | **+10** | **461** | **522** |

   `U_B` 口径：08-28 的函数里，**归一化指令形态在 08-27 中完全找不到**的个数（集合成员，不重复计数）。
   自比给 0 ⇒ 这个口径**没有假阳性**；但 08-19→08-27 这种"正常推进"也有 450，
   **本版是 461**。⇒ **"461 个函数被改了"是错的读法**，这个口径的噪声底就是 ~450。
   能说的只有：**本版的结构变化量与一次普通版本推进同量级，没有出现"整模块新增"那种级别的差异。**

⇒ **（观测）** 这两版之间不存在"272 字节的定点补丁"。`+272` 只是**净尺寸**，
它由几百处函数增删/内联变化相互抵消后剩下的数；逐字节 diff 在这种构建上得不到结论。

### 19.4 唯一离散、无噪声的证据（这五项才是结论）

**(a) 动态符号：新增 `isatty`、`_exit`，没有删任何导入**（**逐位**，`.dynsym` 集合差）

| 版本 | `.dynsym` 条数 | `isatty` | `_exit` | `fflush` |
|---|---:|---|---|---|
| 2024-07-30 | 153 | — | — | — |
| 2026-08-19 | 134 | — | — | ✓ |
| 2026-08-27 | 134 | — | — | ✓ |
| **2026-08-28** | **136** | **✓** | **✓** | ✓ |

`fflush` 从 08-19 就有；**`isatty` 和 `_exit` 是 2026 系列里第一次出现**。
没有新增 PLT 项（`.plt` 896→896、`.rela.plt` 1320→1320，**逐位**）⇒ 这两个符号走 **GOT 间接**
（`R_X86_64_GLOB_DAT`），槽位 `0x9bef40`(`isatty`) / `0x9baae0`(`_exit`)。

**(b) 精确边界的字面量：新增 2 条，消失 0 条**（**逐位**；`(ptr,len)` 口径见 `tools/version_diff.py` §5）

```
+ '  '                                                                    ← 两个空格
+ '/home/lucas/.cargo/registry/src/index.crates.io-1949cf8c6b5b557f/
   clap_builder-4.5.11/src/error/format.rs'
-（无）
```

那条 clap 字面量的 `(ptr,len)` 槽在 `.data.rel.ro` 的 `0x9b05f0`（addend `0x1b694c`，len 104），
**引用它的是 08-28 的 `0x870110`**（9,604 字节）——而这个函数在 08-27 里没有任何形态相同的对应物
（就在 `U_B` 的最大函数榜上）。⇒ **（观测）** clap 错误格式化这一块**是新变得可达的代码**。

去重后的可打印字面量：08-27 **2,258** 条 → 08-28 **2,260** 条。
⚠️ **不要把第二条当成"新引入了 clap"**：`clap_builder 4.5.11` 与 `clap_lex 0.7.2` 在
**08-19 和 08-27 里就已经有 16 条 `panic::Location`**（`parser/parser.rs`、`output/usage.rs`、
`mkeymap.rs` …）。本版只**多了一条** `error/format.rs`——即 clap 错误格式化里的**某个 panic 点
新变得可达**，不是新依赖。

⇒ 这也解释了 `+5,328` 字节 `.rodata` 里为什么**只**捞出 2 条新字面量：
`.rodata` 的合并串表被**重新排序**了（同一个 `IOS_album_holder` 在 08-27 是 section 内 `+0x100`、
在 08-28 是 `+0x40`）。**逐字节 diff `.rodata` 只会得到边界噪声**（实测 77 KB"新字节"里没有一条
是真正的新字符串）。`.rodata` 尺寸 +5,328 与内容之间的关系：**（未知）**，可指认的内容增量只有 2 条字面量。

**(c) 新增的函数**

| 08-28 地址 | 大小 | 做什么（**观测**） |
|---|---:|---|
| `0x3b5290` | 255 B | 调 4 个内部函数后 `call [0x9baad8]`=`fflush`、`call [0x9baae0]`=`_exit` |
| `0x8624d0` | 19 B | 调 `isatty`（`call [0x9bef40]`） |
| `0x8624f0` | 19 B | 同上 |
| `0x862690` | 149 B | 同上 |
| `0x862730` | 149 B | 同上 |
| `0x870110` | 9,604 B | 引用 clap `error/format.rs` 的 `panic::Location`（见 (b)），clap 错误格式化 |

这 5 个函数在 08-27 里**都没有任何形态相同的对应物**（`tools/measure.py` 的"形态独有"= True），
所以它们属于**真正新写/新可达的代码**，不是搬家。

**(d) 模块归属：没有集中在新模块**

`U_B` 的 461 个函数里，只有 73 个能按 `fixtures/module_funcs.tsv` 指到模块名，
分散在 **34 个** `graphwar_*.rs` 模块上（最多的 `graphwar_game_client.rs` 8 个）。
⇒ **（观测）** 本版**不存在"新增了一整个模块"**这种量级的改动。

**(e) 没有可指认的删除**

没有 section 消失、没有导入符号消失、没有字面量消失；`.gcc_except_table` −548 与 `.eh_frame`
−2,188 是展开元数据（函数数反而 +10）。⇒ **（观测）** 本版没删功能。
**（未知）** 个别函数被删无法排除——形态口径有 ~450 的噪声底。

### 19.5 最可能的解释，以及它的证据缺口

**（推断）** 08-28 加了一条**命令行/诊断路径**：clap 的错误格式化 → 判断输出是不是终端
（`isatty`，4 个调用点，正好是 stdin/stdout/stderr 类"这个 fd 是不是 tty"的形态）→ 打印后
`fflush` + `_exit` 直接结束进程。`'  '`（两个空格）也符合 clap 帮助文本的列对齐填充。

**缺什么证据**（所以只能标推断）：

1. `.so` 只导出 `gdext_rust_init`（另一个 `__cxa_thread_atexit_impl` 是 glibc 的），**没有 `main`**。
   在 cdylib 里 `std::env::args()` 确实可用（Linux 上 Rust std 是惰性读 `/proc/self/cmdline`），
   但**这条路径从哪个入口被调到，未知**。
2. 没有运行时证据（本章全部是静态结论；本轮没跑 Frida、没真机触发）。
3. `0x3b5290` 调用的 4 个内部函数（`0x528070`、`0x906700`、`0x90fb50`、`0x9254ab`）**未定性**。

### 19.6 我们 `src/` 的缺口（这是本章对复原进度最直接的一条）

按上面 (a)(b)(c) 的三项，到 `src/` 里查：**三样都没有**。

```bash
grep -rn 'clap' src/ Cargo.toml                 # 无
grep -rnE 'isatty|IsTerminal|env::args' src/     # 无
# `_exit` 只命中 src/graphwar_root_node.rs 里的 "confirm_exit" 之类字样，不是 libc::_exit
```

⇒ **（观测）** 我们的复原实现里**没有 argv/clap 解析、没有终端判定、没有 `fflush`+`_exit` 退出路径**。
是否算"漏了"取决于 §19.5 那条路径到底可不可达：**（未知）**。如果它只是开发者留在里面的调试入口，
不进复原范围也说得过去；如果是玩家可触发的（例如启动参数），那 `src/` 里缺一整条支路。
**在拿到可达性证据之前，不要把它写进任何模块的"已复原"。**

### 19.7 复现（照抄即可，不需要 Ghidra）

```bash
# 0) 前提：四个版本的 .so 放在 ../.reference/steam/<日期>/libgraphwarrust.so（gitignore，不入库）
#    跑工具要用带 capstone 的 venv
V27=../.reference/steam/2026-08-27/libgraphwarrust.so
V28=../.reference/steam/2026-08-28/libgraphwarrust.so

# 1) 节表 + 文件尾死数据 + 函数级对比 + dynsym + 字面量（一次跑完，约 3 分钟）
../.venv/bin/python tools/version_diff.py $V27 $V28

# 2) 函数口径（U_B/U_A、净增函数数、模块归属）
../.venv/bin/python tools/measure.py                      # 08-27 -> 08-28
GW2_OLD=2026-08-19 GW2_NEW=2026-08-27 ../.venv/bin/python tools/measure.py   # 对照实验

# 3) 谁引用了 isatty / _exit（给出 08-28 的函数地址）
../.venv/bin/python tools/sym_refs.py $V28 isatty _exit

# 4) 某个新函数到底碰了什么（间接调用 / RIP 引用 / 能还原成字面量的都还原出来）
../.venv/bin/python tools/func_refs.py $V28 func 0x3b5290

# 5) 单个函数的归一化指令级 diff（例：08-28 的修正器 0x3c5f70）
../.venv/bin/python tools/func_diff.py $V27 $V27 $V28 $V28 0x3c5f70
```

**已经核对过的一条负结果**（值得记）：08-28 的核心算法入口里，
**修正器 `0x3c5f70` 与 08-27 的 `0x4e5040`（这是 08-27 的地址）归一化指令序列完全相同**
（823 字节 / 195 条指令，`shape-ratio = 1.0000`，0 行差异）。96 个不同的原始字节**全部落在
位移/立即数字段内**——注意其中包含少量栈偏移重排（`[rsp+0x30]`→`[rsp+0x40]`、
`0x48`→`0x30`、`0x50`→`0x38`），所以准确的说法是：
⇒ **（观测）** 这条函数**没有增删或替换任何一条指令**，只有地址与栈帧排布变了；
弹道修正的**指令形态**没变。**（未知）** 栈帧排布的变化是否对应局部变量集合的微调，本轮无法判定。
采样器 `0x3c2530`（§18 用 2024 符号表定名为 `GraphwarPathCalculator::calculate_paths`——⚠ **§20 更正**：这个名字在 2.0.60 上锚到的是 **`0x467530`**，不是 `0x3c2530`；`0x3c2530` 零 Location 锚，名字仍是 `未知`（另：它**零直接调用**，只经函数指针槽 `0x9bac98` 被调，
见 `docs/151` §2.5）。本节"没有同尺寸对应物"说的是 `0x3c2530` 这个**名字未知**的函数，与 `0x467530` 无关）在 08-27 侧**没有
同等大小的对应函数**（最接近的是 08-27 的 `0x4e18e0`，1,717 字节，形态相似度 0.859），
⇒ **（未知）** 采样器这一版是否被改过——被重排/内联差异盖住了，本轮的静态口径分辨不出来。
**不要把这一条写成"采样器没变"**。

## 20. 名字 ↔ 2.0.60 地址：用 `panic::Location` 把原版函数名钉到 x86-64 的地址上（2026-11）

### 20.0 一句话

§18 给的是**名字**，而且明说「地址一律是 2024 版的，禁止挪用到 2.0.60」。
本节补上缺的那半：**把名字钉到 2.0.60 (Linux x86-64) 的地址上**——不是靠推断，是靠
`panic::Location` 这个编译期常量做双向唯一的 join。产出 `fixtures/name_to_addr.tsv`。

### 20.1 为什么这次不需要「跨版本推断」

§18 用的物证是 **2024-07-30** 那一版未 strip 的 `.so`，所以它对 2.0.60 只能算 `推断`。
本节换了一份物证：

| 项 | 值 | 档位 |
|---|---|---|
| 名字来源 | **Android `lib/arm64-v8a/libgraphwarrust.so`**（带完整 `.symtab`：18,793 个 `FUNC`，1,300 个含 `graphwar`） | `观测` |
| 它就是 2.0.60 | 同包 `.rea-work/apk/asset/assets/project.binary` 里 `application/config/version` = **`2.0.60`** | `观测` |
| 地址来源 | `.reference/steam/2026-08-28/libgraphwarrust.so`（x86-64，stripped），sha256 `9a538115…` | `观测` |
| 两者同源 | 两侧 `src/*.rs` 的 Location 三元组 **2,035 个，交集 2,035 个，差 0** | `观测` |

⇒ **名字与地址都出自 2.0.60 这一版**，§18 的「两年间没改名」那条 `推断` 在本节**不需要**。
（两边 `src/*.rs` 的 Location 三元组一个不多一个不少，本身就是「同一份源码」的硬证据；
差异全部落在依赖 crate 上：`ring` / `reqwest` / `hyper` / `regex-automata` / `memchr` /
`base64` / `aho-corasick` / `flate2` —— 那些是各架构各自单态化/内联出来的代码路径。）

### 20.2 方法：桥是 `(file, line, col)`

`core::panic::Location` 的布局（rustc 1.79 起未变）：

```
struct Location { file: &'static str, line: u32, col: u32 }   // 24 字节
```

编译器把它写进 `.data.rel.ro`：第 0 个 8 字节槽是 `R_*_RELATIVE` 重定位，addend 指向
`.rodata` 里的文件名字面量；槽位 +8 是 `len`；+16/+20 是 `line`/`col`。
**这四个字段全是编译期常量，与指令集无关**，于是：

```
Android arm64:  符号名  ↔  它引用的 (file,line,col) 集合
Linux x86-64 :  地址    ↔  它引用的 (file,line,col) 集合
                            ↓ 按 (file,line,col) join
                符号名  ↔  x86-64 地址
```

三个实现要点（都会静默影响结果，写下来免得后人重踩）：

1. **join 的键用三元组，不用 `(file,line)`**。同一行常有两个 `.expect()`：本二进制里
   **281** 个 `(file,line)` 带 >1 个 `col`。只用 `(file,line)` 会把本来唯一的锚**人为**变成歧义。
2. **两侧必须用同一套「什么算引用了这个 Location」的规则**。取地址（x86 `lea` / arm64
   `adrp+add`）和取字段（`mov rax,[loc]`、`ldr x0,[x8,#off]`）都算；实现见
   `LocIndex.lookup()`（命中 `loc`、`loc+8`、`loc+16` 三者都归到 `loc`）。
   规则不对称会直接制造假歧义。
3. **arm64 的寄存器跟踪必须在 `bl`/`b`/`ret` 处清空**。不清的话陈旧值会在后续基本块里
   被当成 Location 地址——第一版实测 arm64 只解出 2,783 个键、x86 侧 4,666 个，
   差的就是这一类（改了之后 arm64 侧 src Location 覆盖率是 2,040/2,040）。

### 20.3 产出与覆盖统计

分母口径：`graphwar*` 符号 demangle 后、去掉 gdext/rustc 样板（`__register_methods` /
`panic_cold_explicit` / `__init` …）与 `{{closure}}`、再按地址去重，得到
**758 个有源码级方法名的原版函数**，分布在 **80 个模块**。

| 结果 | 行数 | 占比 | 含义 |
|---|---|---|---|
| `唯一锚` | **327** | 43.1% | 名字 ↔ 地址**已落定**（311 条直接双向唯一 + 16 条消去法） |
| `歧义` | 171 | 22.6% | 有锚，但没有一个是两侧一对一 ⇒ **不选**，候选写进 `evidence` 列 |
| `未知` | 260 | 34.3% | 全函数体**不引用任何 `panic::Location`** ⇒ 这条路定不了名 |
| `次级证据` | **0** | — | **有意不产出**，理由见 §20.7 |

地址覆盖 **60 / 80 个模块**。落地最多的：`graphwar_level_manager` 40、
`graphwar_game_state_manager` 34、`graphwar_setup_control` 14、`graphwar_turn_manager` 13。

两侧各自的中间量（`tools/name_bridge.py stats` 会全部打印）：

| 项 | arm64 (Android 2.0.60) | x86-64 (Linux 2.0.60) |
|---|---|---|
| 函数数 | 12,609（`.symtab`，限 `.text`） | 13,263（Ghidra 起点表） |
| `Location` 结构体 | 5,223（src 2,040） | 5,300（src 2,042） |
| 带任意锚的函数 | 1,722 | 3,107 |
| 带 `src/*.rs` 锚的函数 | 532 | 527 |
| 被引用的键（三元组） | 2,783 | 4,666 |

> arm64 侧的键数少是**真的少**，不是漏：它在依赖 crate 上把大量 panic 路径内联掉了。
> 但 `src/*.rs` 这一半两侧都是全覆盖（arm64 2,040/2,040 个 src 结构体都被引用到，
> x86 2,042/2,042），所以**游戏代码的锚不缺**。

### 20.4 质量指标：歧义率就是这次方法的分母

| 口径 | 歧义率 | 说明 |
|---|---|---|
| 仅 `src/*.rs`，键 = `(file,line,col)` | **3.5%**（72 / 2,035） | 本方法的主指标 |
| 仅 `src/*.rs`，键退化到 `(file,line)` | **3.8%**（70 / 1,833） | 任务口径要求报的那个数：**「同一行被多个函数共享」只值 0.3 个百分点** |

**歧义是内生的、而且两侧对称**：把每个键的「arm64 侧有几个函数引用 / x86 侧有几个」
画成表，几乎全落在对角线上——`(1,1)` 1,963 个、`(2,2)` 32、`(4,4)` 15、`(3,3)` 6、
`(6,6)` 3、`(8,8)` 2、`(45,45)` 2。两侧独立算出来的重数**相等**，这既是「同一份源码」的
旁证，也说明歧义来自源码本身（同一行被 N 个函数内联），不是我这边漏检。

另外三条检查（都只是**校验**，不参与配对）：

* **与 §18 独立对账（最强的一条）**：§18 用 2024 版符号表记下
  `GraphwarPathCalculator::calculate_paths` 的 9 个锚，本节在 2.0.60 的 `0x467530` 上解出的
  **是同样那 9 个**（`45:108 / 49:38 / 59:108 / 60:113 / 65:45 / 66:48 / 86:37 / 86:70 / 105:71`），
  函数字节数 5,408（§18 记 2024 版 5,351）。两份物证、两版代码、独立算法，锚点集合逐个相同。
* **函数大小比** x86/arm64 中位数 **1.06**，98.6% 的配对落在 `[1/3, 3]` 内。
* **次序相关**（Spearman）0.70 —— 偏低，但这是**预期**的：§19 已证这一版函数被整体重排，
  且两个架构的内联策略本就不同。**它不构成「配对错了」的证据，也不被用来配对。**

### 20.5 具体结论（本节最该被引用的三行）

| 地址（ELF 虚地址） | 名字 | 证据 | 档位 |
|---|---|---|---|
| **`0x3c2bc0`** | **`GraphwarShotCalculator::calculate_shot_results`** | **13 个 `src/*.rs` 锚**（12 个 `graphwar_shot_calculator.rs` + 1 个 `graphwar_obstacle_manager.rs`），其中 **11 个双向唯一**；12,432 B（arm64 同名为 8,760 B） | **`观测`** |
| **`0x467530`** | **`GraphwarPathCalculator::calculate_paths`** | 模块自己的 9 个 Location 锚**全部**落在它体内（+0x1138 起的一段冷 panic 块），5,408 B（arm64 同名 4,812 B） | **`观测`** |
| **`0x4ed670`** | **`MathFunction::new`** | 锚 `src/math_function.rs:75:10`；与 §18 记的 2024 版同名同锚 | **`观测`** |

### 20.6 顺手回答的两个问题（本节的起因）

**问：采样器 `0x3c2530` 和开火结算 `0x3c2bc0` 到底有没有锚？**

| 函数 | 有锚吗 | 能否定名 |
|---|---|---|
| 开火结算 **`0x3c2bc0`** | **有，13 个**（11 个双向唯一） | **能** → `GraphwarShotCalculator::calculate_shot_results`（`观测`） |
| 采样器 **`0x3c2530`** | **没有，0 个**（1,680 B 全函数体零 Location 引用） | **不能** → 名字仍是 `未知`。可达性已结案（`docs/151` §2.5）：**零 `call rel32`**，唯一入口是函数指针槽 `0x9bac98`，使用者只有 `0x3c30c1`、`0x3e2d35` 两处 |

所以 `docs/00-status.md` 说「求值器 `0x4eb9d0`、采样器 `0x3c2530` 全函数体零 Location 引用」
**是对的**（`0x4eb9d0` 复核也是 0 个）——但 **`0x3c2bc0` 不是**，见 §20.7 第 1 条。

**附带纠正一个被传错的事实**：`calculate_paths` 不在 `0x3c2530`，在 **`0x467530`**。
`0x3c2530` 引用的浮点常量是 `0.001` / `6.0` / `15.0` / `25.0` / `200.0`
（= 容差、`|y|≤15`、`|x|≤25`、`200/step` 的点预算，与 `AGENTS.md` 的硬事实逐个对上），
而 `0x467530` 一个都不引用 ⇒ **两者是不同函数，采样核心没有被内联进 `calculate_paths`**。
`0x3c2530` 的模块归属因此**没有锚点证据**；它是不是 `calculate_paths` 里被 outlining
出来的一段（arm64 侧 `graphwar_path_calculator` 只有 `calculate_paths` 一个符号），
本节**判定不了**，标 `未知`。

### 20.7 与既有文档冲突的地方（逐条）

1. **`§17.1` 说「`0x3c2bc0` 本体没有 panic 锚」→ 证否**。
   它有 13 个 `src/*.rs` 锚、11 个双向唯一。判据：`tools/name_bridge.py probe 0x3c2bc0`
   （会把每个锚的两侧 owner 数与 arm64 符号名都打出来）。**以本节为准**，§17.1 那两行已就地更正。
2. **`§17.1` 说 `graphwar_path_calculator` 模块「只归属到 1 个辅助函数（0x469630/0x4696d0）」→ 更正**。
   该模块自己的 9 个锚全部落在 `0x467530`。`0x469630`/`0x4696d0` 只有 160 B，是 panic/drop 胶水，
   不是模块的本体函数。
3. **`§18` 的名字表把「采样器 `0x3c2530`」直接写成 `calculate_paths` → 更正（名字对，地址错）**。
   名字确实是 `calculate_paths`，但地址是 `0x467530`。
4. **`§19` 结尾「采样器 `0x3c2530` …定名为 `calculate_paths`」→ 同上，已就地加更正**。
5. **对本项目最要紧的一条**：`docs/04`（点序列采样）通篇以 `0x3c2530` 为题眼，
   而 `graphwar_path_calculator.rs` 这个名字对应的地址是 `0x467530`。
   ⇒ 关于「哪段代码在哪个文件里」的归属，`docs/04` 的**行为**结论（`hi = mid2`、24/24 逐位相等）
   **不受影响**，但它的**文件名归属**缺锚点支持。`src/graphwar_path_calculator.rs` 该装
   `0x467530` 还是 `0x3c2530`，需要另找证据（字符串引用 / 调用邻居），本轮**不猜**。

### 20.8 局限（别把这些当结论）

* **`歧义` 的 171 行没有地址**。其中 9 条是「一个名字在 x86 侧被拆成多个函数」
  （内联策略不同导致的拆分，例如 `GraphwarGameRecorder::save_game` → 3 个候选地址）。
  这类**只能人工按模块一致性挑一个**，`evidence` 列已给候选与票数，本节不选。
* **`未知` 的 260 行是硬边界**：没有 `panic`/`unwrap`/`expect` 的函数，这条路永远定不了名。
  `0x3c2530` 就是典型。
* 本节**不产出 `次级证据`**：§19 已证 08-27→08-28 函数被整体重排、`.text` 净差只有 +272 字节，
  大小/形态相似度在这个版本对上**分辨不出来**（采样器在 08-27 侧最接近的 `0x4e18e0`
  相似度只有 0.859）；字符串引用又只证明「被这片代码引用」、不证明归属（§16.4 第 3 条）。
  ⇒ 宁缺勿错，无锚一律 `未知`。
* x86 侧函数边界用的是 Ghidra 起点表（`analysis/funcstarts_ghidra_va.pkl`，13,263 条），
  **不是** `.eh_frame` 那份错的。若某个函数缺条目，它体内的引用会被记到前一个函数上；
  这使得个别配对可能整体错位——`次序相关 0.70` 里有多少是这种噪声，本轮没分离出来。
* 名字来自 **arm64** 符号表，`src_file:line` 是两侧共同的编译期常量；**arm64 地址一律没进任何表**。

### 20.9 怎么复算（不依赖本节，任何人可重跑）

```bash
# 一条命令重建核心交付物（约 80 s：capstone 全量扫两个 .so 的 .text）
../.venv/bin/python tools/name_bridge.py build        # 写 fixtures/name_to_addr.tsv

../.venv/bin/python tools/name_bridge.py stats        # 覆盖/歧义率/对账指标
../.venv/bin/python tools/name_bridge.py probe 0x3c2530 0x3c2bc0   # 某地址有没有锚
../.venv/bin/python tools/name_bridge.py module graphwar_shot_calculator
../.venv/bin/python tools/name_bridge.py conflicts    # 「一个名字被拆成多个函数」的 9 条
```

输入路径可用 `--arm64 / --x86 / --funcstarts` 或环境变量
`GW2_ARM64_SO` / `GW2_X86_SO` / `GW2_FUNCSTARTS` 覆盖，默认在这台机器上是：

* arm64：`.rea-work/apk/arm64/lib/arm64-v8a/libgraphwarrust.so`
* x86-64：`.reference/steam/2026-08-28/libgraphwarrust.so`（与仓库根 `libgraphwarrust.so` 同 sha256）
* 函数起点：`analysis/funcstarts_ghidra_va.pkl`（向上逐级查找，**不要**换成 `funcstarts.pkl`）

`fixtures/name_to_addr.tsv` 的列：
`module / type / method / x86_addr / src_file / src_line / join_kind / evidence`。
`x86_addr` 是 **ELF 虚地址**，Ghidra/REA 地址 = 该值 + `0x100000`（只加一次）；
`join_kind` ∈ `唯一锚 / 歧义 / 次级证据 / 未知`，其中 `唯一锚` 的 `evidence` 会写明
是「直接唯一」还是「消去法唯一」。
## 21. 327 个原版函数的真名索引（按模块）

> 由 `fixtures/name_to_addr.tsv` 汇总；`唯一锚` 行才有 x86 地址。
> 生成依据见 §20（Android 2.0.60 arm64 的 `.symtab` × `panic::Location` × Linux 2.0.60）。
> **地址口径**：下表是 ELF 虚地址，Ghidra/REA 地址 = 该值 + `0x100000`。

### effect_drawer（5 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `draw` | `EffectDrawer` | `0x4e1520` | `src/effect_drawer.rs:356` |
| `ready` | `EffectDrawer` | `0x4e25b0` | `src/effect_drawer.rs:479` |
| `ready` | `EffectDrawer` | `0x4e2a30` | `src/effect_drawer.rs:291` |
| `ready` | `EffectDrawer` | `0x4e2d50` | `src/effect_drawer.rs:456` |
| `process` | `EffectDrawer` | `0x4e2f80` | `src/effect_drawer.rs:250` |

### entity_drawer（8 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `draw` | `EntityDrawer` | `0x4b2890` | `src/entity_drawer.rs:244` |
| `ready` | `EntityDrawer` | `0x4b4130` | `src/entity_drawer.rs:532` |
| `process` | `EntityDrawer` | `0x4b4b60` | `src/entity_drawer.rs:60` |
| `update_sprite` | `EntityDrawer` | `0x4b9530` | `src/entity_drawer.rs:192` |
| `get_entity_hat_sprite` | `EntityDrawer` | `0x4b9e70` | `src/entity_drawer.rs:369` |
| `get_entity_name_label` | `EntityDrawer` | `0x4ba4a0` | `src/entity_drawer.rs:398` |
| `get_entity_face_sprite` | `EntityDrawer` | `0x4bb0a0` | `src/entity_drawer.rs:346` |
| `get_entity_skin_sprite` | `EntityDrawer` | `0x4bb6b0` | `src/entity_drawer.rs:323` |

### function_button_manager（2 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `new` | `FunctionButtonManager` | `0x3f0270` | `src/function_button_manager.rs:28` |
| `new` | `FunctionButtonManager` | `0x3f06b0` | `src/function_button_manager.rs:33` |

### function_drawer（1 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `update_function` | `FunctionDrawer` | `0x498c70` | `src/function_drawer.rs:45` |

### function_history_recorder（1 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `handle_function_fire_event` | `FunctionHistoryRecorder` | `0x3f0e40` | `src/function_history_recorder.rs:66` |

### graphwar_audio_control（5 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `game_state_event` | `GraphwarAudioControl` | `0x4bef20` | `src/graphwar_audio_control.rs:351` |
| `effect_info_event` | `GraphwarAudioControl` | `0x4bf090` | `src/graphwar_audio_control.rs:328` |
| `new` | `GraphwarAudioControl` | `0x4bf550` | `src/graphwar_audio_control.rs:245` |
| `process` | `GraphwarAudioControl` | `0x4bfe10` | `src/graphwar_audio_control.rs:170` |
| `set_muted` | `GraphwarAudioControl` | `0x4c11d0` | `src/graphwar_audio_control.rs:362` |

### graphwar_backend（5 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `button_pressed` | `GraphwarBackend` | `0x514a10` | `src/graphwar_game_client.rs:186` |
| `subscribe_to_event` | `GraphwarBackend` | `0x514b40` | `src/graphwar_backend.rs:344` |
| `resubscribe_to_events` | `GraphwarBackend` | `0x514d80` | `src/graphwar_backend.rs:350` |
| `start_client_to_replay` | `GraphwarBackend` | `0x514f20` | `src/graphwar_backend.rs:173` |
| `process` | `GraphwarBackend` | `0x515dc0` | `src/graphwar_backend.rs:79` |

### graphwar_campaign_control（1 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `show_hide_campaign_levels` | `GraphwarCampaignControl` | `0x418820` | `src/graphwar_campaign_control.rs:94` |

### graphwar_client_connection_handler（7 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `disconnect` | `GraphwarClientConnectionHandler` | `0x4592d0` | `src/graphwar_client_connection_handler.rs:150` |
| `forward_event` | `GraphwarClientConnectionHandler` | `0x459690` | `src/graphwar_client_connection_handler.rs:255` |
| `get_connection_state` | `GraphwarClientConnectionHandler` | `0x459840` | `src/graphwar_client_connection_handler.rs:161` |
| `handle_connected_to_server` | `GraphwarClientConnectionHandler` | `0x459950` | `src/graphwar_client_connection_handler.rs:249` |
| `new` | `GraphwarClientConnectionHandler` | `0x4599f0` | `src/graphwar_client_connection_handler.rs:65` |
| `tick` | `GraphwarClientConnectionHandler` | `0x459f20` | `src/graphwar_client_connection_handler.rs:190` |
| `connect` | `GraphwarClientConnectionHandler` | `0x45a340` | `src/graphwar_client_connection_handler.rs:124` |

### graphwar_color_manager（5 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `set_color` | `GraphwarColorManager` | `0x3e2830` | `src/graphwar_color_manager.rs:114` |
| `add_team_color` | `GraphwarColorManager` | `0x464d10` | `src/graphwar_color_manager.rs:92` |
| `send_all_info_events` | `GraphwarColorManager` | `0x465460` | `src/graphwar_color_manager.rs:124` |
| `handle_entity_removed_event` | `GraphwarColorManager` | `0x465570` | `src/graphwar_color_manager.rs:134` |
| `new` | `GraphwarColorManager` | `0x465620` | `src/graphwar_color_manager.rs:46` |

### graphwar_computer_player_manager（5 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `handle_tick` | `GraphwarComputerPlayerManager` | `0x4785f0` | `src/graphwar_computer_player_manager.rs:221` |
| `add_computer_player` | `GraphwarComputerPlayerManager` | `0x478fc0` | `src/graphwar_computer_player_manager.rs:195` |
| `handle_turn_info_event` | `GraphwarComputerPlayerManager` | `0x479520` | `src/graphwar_computer_player_manager.rs:276` |
| `handle_entity_removed_event` | `GraphwarComputerPlayerManager` | `0x47a520` | `src/graphwar_computer_player_manager.rs:331` |
| `new` | `GraphwarComputerPlayerManager` | `0x47a720` | `src/graphwar_computer_player_manager.rs:84` |

### graphwar_draw_util（1 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `get_team_overview` | `GraphwarDrawUtil` | `0x4be6e0` | `src/graphwar_draw_util.rs:28` |

### graphwar_effect_manager（1 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `tick` | `GraphwarEffectManager` | `0x519d80` | `src/graphwar_effect_manager.rs:103` |

### graphwar_entity_effect_manager（3 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `subscribe_to_events_event_handler` | `GraphwarEntityEffectManager` | `0x4782f0` | `src/graphwar_entity_effect_manager.rs:67` |
| `subscribe_to_events_event_handler` | `GraphwarEntityEffectManager` | `0x4783f0` | `src/graphwar_entity_effect_manager.rs:77` |
| `new` | `GraphwarEntityEffectManager` | `0x478490` | `src/graphwar_entity_effect_manager.rs:35` |

### graphwar_event_handler（2 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `process_events` | `GraphwarEventHandler` | `0x3d3630` | `src/graphwar_event_handler.rs:467` |
| `subscribe_to_event` | `GraphwarEventHandler` | `0x3d38f0` | `src/graphwar_event_handler.rs:396` |

### graphwar_function_evolutionator（4 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `score_function` | `GraphwarFunctionEvolutionator` | `0x51a750` | `src/graphwar_function_evolutionator.rs:306` |
| `calculate_functions` | `GraphwarFunctionEvolutionator` | `0x51b440` | `src/graphwar_function_evolutionator.rs:106` |
| `calculate_functions_old` | `GraphwarFunctionEvolutionator` | `0x51d080` | `src/graphwar_function_evolutionator.rs:203` |
| `new` | `GraphwarFunctionEvolutionator` | `0x51eb90` | `src/graphwar_function_evolutionator.rs:67` |

### graphwar_function_input（7 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `force_update_cb` | `GraphwarFunctionInput` | `0x4f2200` | `src/graphwar_function_input.rs:327` |
| `move_caret_left` | `GraphwarFunctionInput` | `0x4f3210` | `src/graphwar_function_input.rs:253` |
| `move_caret_right` | `GraphwarFunctionInput` | `0x4f3910` | `src/graphwar_function_input.rs:145` |
| `delete_token_at_caret` | `GraphwarFunctionInput` | `0x4f44c0` | `src/graphwar_function_input.rs:97` |
| `delete_token_after_caret` | `GraphwarFunctionInput` | `0x4f4a60` | `src/graphwar_function_input.rs:198` |
| `ready` | `GraphwarFunctionInput` | `0x4fd1b0` | `src/graphwar_function_input.rs:508` |
| `process` | `GraphwarFunctionInput` | `0x4fd4a0` | `src/graphwar_function_input.rs:521` |

### graphwar_function_manager（7 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `get_function` | `GraphwarFunctionManager` | `0x455b60` | `src/graphwar_function_manager.rs:165` |
| `set_function` | `GraphwarFunctionManager` | `0x455e30` | `src/graphwar_function_manager.rs:152` |
| `get_function_text` | `GraphwarFunctionManager` | `0x4565f0` | `src/graphwar_function_manager.rs:169` |
| `set_function_points` | `GraphwarFunctionManager` | `0x456810` | `src/graphwar_function_manager.rs:192` |
| `set_function_active_tick` | `GraphwarFunctionManager` | `0x456b80` | `src/graphwar_function_manager.rs:181` |
| `get_active_functions_on_tick` | `GraphwarFunctionManager` | `0x456df0` | `src/graphwar_function_manager.rs:208` |
| `get_active_functions_on_tick_no_fade` | `GraphwarFunctionManager` | `0x456f80` | `src/graphwar_function_manager.rs:213` |

### graphwar_game_client（11 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `disconnect` | `GraphwarGameClient` | `0x516370` | `src/graphwar_game_client.rs:118` |
| `fire_function` | `GraphwarGameClient` | `0x516510` | `src/graphwar_game_client.rs:152` |
| `request_add_bot` | `GraphwarGameClient` | `0x516970` | `src/graphwar_game_client.rs:152` |
| `update_function` | `GraphwarGameClient` | `0x516ad0` | `src/graphwar_game_client.rs:152` |
| `wait_for_players` | `GraphwarGameClient` | `0x516fd0` | `src/graphwar_game_client.rs:101` |
| `send_chat_message` | `GraphwarGameClient` | `0x5172d0` | `src/graphwar_game_client.rs:152` |
| `request_lock_change` | `GraphwarGameClient` | `0x517490` | `src/graphwar_game_client.rs:152` |
| `new` | `GraphwarGameClient` | `0x517690` | `src/graphwar_game_client.rs:53` |
| `tick` | `GraphwarGameClient` | `0x518240` | `src/graphwar_game_client.rs:139` |
| `connect` | `GraphwarGameClient` | `0x518320` | `src/graphwar_game_client.rs:93` |
| `process` | `GraphwarGameClient` | `0x518400` | `src/graphwar_game_client.rs:130` |

### graphwar_game_recorder（2 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `subscribe_to_events` | `GraphwarGameRecorder` | `0x3d4fa0` | `src/graphwar_game_recorder.rs:107` |
| `save_game` | `GraphwarGameRecorder` | `0x3d5740` | `src/graphwar_game_recorder.rs:150` |

### graphwar_game_server（3 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `subscribe_to_room_info_updates` | `GameServerData` | `0x44e8f0` | `src/graphwar_game_server.rs:264` |
| `start` | `GraphwarGameServer` | `0x44f990` | `src/graphwar_game_server.rs:130` |
| `game_server_thread` | `_` | `0x4500c0` | `src/graphwar_game_server.rs:219` |

### graphwar_game_state_manager（34 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `report_fired_function` | `GraphwarGameStateManager` | `0x3e2830` | `src/graphwar_game_state_manager.rs:677` |
| `add_target` | `GraphwarGameStateManager` | `0x46f310` | `src/graphwar_game_state_manager.rs:593` |
| `start_game` | `GraphwarGameStateManager` | `0x46f690` | `src/graphwar_game_state_manager.rs:191` |
| `handle_tick` | `GraphwarGameStateManager` | `0x470840` | `src/graphwar_game_state_manager.rs:256` |
| `set_all_alive` | `GraphwarGameStateManager` | `0x470b70` | `src/graphwar_game_state_manager.rs:607` |
| `fire_functions` | `GraphwarGameStateManager` | `0x470eb0` | `src/graphwar_game_state_manager.rs:256` |
| `set_turn_limit` | `GraphwarGameStateManager` | `0x472400` | `src/graphwar_game_state_manager.rs:182` |
| `execute_results` | `GraphwarGameStateManager` | `0x472470` | `src/graphwar_game_state_manager.rs:256` |
| `get_alive_teams` | `GraphwarGameStateManager` | `0x473520` | `src/graphwar_game_state_manager.rs:867` |
| `remove_all_players` | `GraphwarGameStateManager` | `0x4737a0` | `src/graphwar_game_state_manager.rs:485` |
| `request_new_player` | `GraphwarGameStateManager` | `0x4739c0` | `src/graphwar_game_state_manager.rs:282` |
| `handle_chat_message` | `GraphwarGameStateManager` | `0x473d00` | `src/graphwar_game_state_manager.rs:1187` |
| `request_change_team` | `GraphwarGameStateManager` | `0x473e50` | `src/graphwar_game_state_manager.rs:306` |
| `handle_graphics_info` | `GraphwarGameStateManager` | `0x4741a0` | `src/graphwar_game_state_manager.rs:1147` |
| `setup_and_start_game` | `GraphwarGameStateManager` | `0x474490` | `src/graphwar_game_state_manager.rs:458` |
| `add_soldier_to_player` | `GraphwarGameStateManager` | `0x474a10` | `src/graphwar_game_state_manager.rs:503` |
| `request_fire_function` | `GraphwarGameStateManager` | `0x4754c0` | `src/graphwar_game_state_manager.rs:655` |
| `request_remove_player` | `GraphwarGameStateManager` | `0x475590` | `src/graphwar_game_state_manager.rs:334` |
| `handle_function_points` | `GraphwarGameStateManager` | `0x4758b0` | `src/graphwar_game_state_manager.rs:1129` |
| `queue_end_turn_trigger` | `GraphwarGameStateManager` | `0x4759f0` | `src/graphwar_game_state_manager.rs:191` |
| `request_update_function` | `GraphwarGameStateManager` | `0x475f50` | `src/graphwar_game_state_manager.rs:635` |
| `set_player_num_soldiers` | `GraphwarGameStateManager` | `0x476320` | `src/graphwar_game_state_manager.rs:370` |
| `request_axis_mode_change` | `GraphwarGameStateManager` | `0x4764b0` | `src/graphwar_game_state_manager.rs:393` |
| `request_time_mode_change` | `GraphwarGameStateManager` | `0x4765f0` | `src/graphwar_game_state_manager.rs:426` |
| `request_turn_mode_change` | `GraphwarGameStateManager` | `0x476730` | `src/graphwar_game_state_manager.rs:415` |
| `remove_soldier_from_player` | `GraphwarGameStateManager` | `0x476830` | `src/graphwar_game_state_manager.rs:544` |
| `handle_entity_removed_event` | `GraphwarGameStateManager` | `0x476a20` | `src/graphwar_game_state_manager.rs:1064` |
| `handle_new_connection_event` | `GraphwarGameStateManager` | `0x477140` | `src/graphwar_game_state_manager.rs:203` |
| `request_function_mode_change` | `GraphwarGameStateManager` | `0x477410` | `src/graphwar_game_state_manager.rs:404` |
| `handle_connection_removed_event` | `GraphwarGameStateManager` | `0x477540` | `src/graphwar_game_state_manager.rs:494` |
| `new` | `GraphwarGameStateManager` | `0x477bc0` | `src/graphwar_game_state_manager.rs:116` |
| `set_lock` | `GraphwarGameStateManager` | `0x477fa0` | `src/graphwar_game_state_manager.rs:454` |
| `set_name` | `GraphwarGameStateManager` | `0x478010` | `src/graphwar_game_state_manager.rs:203` |
| `set_state` | `GraphwarGameStateManager` | `0x4780c0` | `src/graphwar_game_state_manager.rs:223` |

### graphwar_graphics_manager（6 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `set_hat_graphics` | `GraphwarGraphicsManager` | `0x468a50` | `src/graphwar_graphics_manager.rs:78` |
| `set_face_graphics` | `GraphwarGraphicsManager` | `0x468b60` | `src/graphwar_graphics_manager.rs:69` |
| `set_skin_graphics` | `GraphwarGraphicsManager` | `0x468c70` | `src/graphwar_graphics_manager.rs:60` |
| `send_all_info_events` | `GraphwarGraphicsManager` | `0x468d80` | `src/graphwar_graphics_manager.rs:88` |
| `handle_entity_removed_event` | `GraphwarGraphicsManager` | `0x469220` | `src/graphwar_graphics_manager.rs:108` |
| `new` | `GraphwarGraphicsManager` | `0x469390` | `src/graphwar_graphics_manager.rs:38` |

### graphwar_lan_broadcaster_v6（4 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `set_room_info` | `GraphwarLanBroadcasterV6` | `0x4572c0` | `src/graphwar_lan_broadcaster_v6.rs:141` |
| `new` | `GraphwarLanBroadcasterV6` | `0x457480` | `src/graphwar_lan_broadcaster_v6.rs:35` |
| `start` | `GraphwarLanBroadcasterV6` | `0x457600` | `src/graphwar_lan_broadcaster_v6.rs:59` |
| `process` | `GraphwarLanBroadcasterV6` | `0x457790` | `src/graphwar_lan_broadcaster_v6.rs:86` |

### graphwar_lan_vbox（1 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `process` | `GraphwarLanVBox` | `0x4f90b0` | `src/graphwar_lan_vbox.rs:90` |

### graphwar_level_generator（4 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `place_entity` | `GraphwarLevelGenerator` | `0x465a70` | `src/graphwar_level_generator.rs:208` |
| `generate_level` | `GraphwarLevelGenerator` | `0x4661a0` | `src/graphwar_level_generator.rs:94` |
| `generate_terrain` | `GraphwarLevelGenerator` | `0x466c40` | `src/graphwar_level_generator.rs:179` |
| `generate_level_custom` | `GraphwarLevelGenerator` | `0x466d20` | `src/graphwar_level_generator.rs:49` |

### graphwar_level_manager（40 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `setup_level` | `GraphwarLevelManager` | `0x499740` | `src/graphwar_level_manager.rs:121` |
| `setup_level_0` | `GraphwarLevelManager` | `0x49e570` | `src/graphwar_level_manager.rs:148` |
| `setup_level_0` | `GraphwarLevelManager` | `0x49e650` | `src/graphwar_level_manager.rs:153` |
| `setup_level_1` | `GraphwarLevelManager` | `0x49e880` | `src/graphwar_level_manager.rs:223` |
| `setup_level_1` | `GraphwarLevelManager` | `0x49eab0` | `src/graphwar_level_manager.rs:218` |
| `setup_level_2` | `GraphwarLevelManager` | `0x49eb90` | `src/graphwar_level_manager.rs:293` |
| `setup_level_2` | `GraphwarLevelManager` | `0x49f1c0` | `src/graphwar_level_manager.rs:286` |
| `setup_level_3` | `GraphwarLevelManager` | `0x49f370` | `src/graphwar_level_manager.rs:379` |
| `setup_level_4` | `GraphwarLevelManager` | `0x49f510` | `src/graphwar_level_manager.rs:409` |
| `setup_level_4` | `GraphwarLevelManager` | `0x49fea0` | `src/graphwar_level_manager.rs:441` |
| `setup_level_5` | `GraphwarLevelManager` | `0x4a04d0` | `src/graphwar_level_manager.rs:501` |
| `setup_level_5` | `GraphwarLevelManager` | `0x4a0db0` | `src/graphwar_level_manager.rs:540` |
| `setup_level_6` | `GraphwarLevelManager` | `0x4a1310` | `src/graphwar_level_manager.rs:581` |
| `setup_level_6` | `GraphwarLevelManager` | `0x4a1cd0` | `src/graphwar_level_manager.rs:615` |
| `setup_level_7` | `GraphwarLevelManager` | `0x4a2430` | `src/graphwar_level_manager.rs:689` |
| `setup_level_7` | `GraphwarLevelManager` | `0x4a2dc0` | `src/graphwar_level_manager.rs:721` |
| `setup_level_8` | `GraphwarLevelManager` | `0x4a33f0` | `src/graphwar_level_manager.rs:782` |
| `setup_level_8` | `GraphwarLevelManager` | `0x4a3df0` | `src/graphwar_level_manager.rs:817` |
| `setup_level_9` | `GraphwarLevelManager` | `0x4a43a0` | `src/graphwar_level_manager.rs:879` |
| `setup_level_9` | `GraphwarLevelManager` | `0x4a4c80` | `src/graphwar_level_manager.rs:918` |
| `setup_level_10` | `GraphwarLevelManager` | `0x4a5390` | `src/graphwar_level_manager.rs:995` |
| `setup_level_11` | `GraphwarLevelManager` | `0x4a5940` | `src/graphwar_level_manager.rs:1099` |
| `setup_level_12` | `GraphwarLevelManager` | `0x4a5e80` | `src/graphwar_level_manager.rs:1168` |
| `setup_level_12` | `GraphwarLevelManager` | `0x4a6020` | `src/graphwar_level_manager.rs:1175` |
| `setup_level_13` | `GraphwarLevelManager` | `0x4a63d0` | `src/graphwar_level_manager.rs:1258` |
| `setup_level_14` | `GraphwarLevelManager` | `0x4a6980` | `src/graphwar_level_manager.rs:1320` |
| `setup_level_14` | `GraphwarLevelManager` | `0x4a73b0` | `src/graphwar_level_manager.rs:1362` |
| `setup_level_15` | `GraphwarLevelManager` | `0x4a78f0` | `src/graphwar_level_manager.rs:1403` |
| `setup_level_15` | `GraphwarLevelManager` | `0x4a8320` | `src/graphwar_level_manager.rs:1445` |
| `setup_level_16` | `GraphwarLevelManager` | `0x4a8860` | `src/graphwar_level_manager.rs:1488` |
| `setup_level_16` | `GraphwarLevelManager` | `0x4a91b0` | `src/graphwar_level_manager.rs:1521` |
| `setup_level_16` | `GraphwarLevelManager` | `0x4a93e0` | `src/graphwar_level_manager.rs:1516` |
| `setup_level_17` | `GraphwarLevelManager` | `0x4a94c0` | `src/graphwar_level_manager.rs:1555` |
| `setup_level_17` | `GraphwarLevelManager` | `0x4a9f00` | `src/graphwar_level_manager.rs:1590` |
| `setup_level_18` | `GraphwarLevelManager` | `0x4aa640` | `src/graphwar_level_manager.rs:1664` |
| `setup_level_18` | `GraphwarLevelManager` | `0x4aafc0` | `src/graphwar_level_manager.rs:1704` |
| `setup_level_19` | `GraphwarLevelManager` | `0x4ab500` | `src/graphwar_level_manager.rs:1744` |
| `setup_level_19` | `GraphwarLevelManager` | `0x4abf00` | `src/graphwar_level_manager.rs:1785` |
| `setup_level_20` | `GraphwarLevelManager` | `0x4ac440` | `src/graphwar_level_manager.rs:1826` |
| `setup_level_20` | `GraphwarLevelManager` | `0x4ace40` | `src/graphwar_level_manager.rs:1867` |

### graphwar_life_manager（9 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `get_death_tick` | `GraphwarLifeManager` | `0x453a60` | `src/graphwar_life_manager.rs:118` |
| `get_all_entities` | `GraphwarLifeManager` | `0x453c60` | `src/graphwar_life_manager.rs:139` |
| `set_queued_death` | `GraphwarLifeManager` | `0x453de0` | `src/graphwar_life_manager.rs:123` |
| `handle_tick_event` | `GraphwarLifeManager` | `0x454020` | `src/graphwar_life_manager.rs:175` |
| `send_all_info_events` | `GraphwarLifeManager` | `0x454120` | `src/graphwar_life_manager.rs:144` |
| `handle_entity_removed_event` | `GraphwarLifeManager` | `0x454420` | `src/graphwar_life_manager.rs:154` |
| `new` | `GraphwarLifeManager` | `0x454790` | `src/graphwar_life_manager.rs:76` |
| `get_alive` | `GraphwarLifeManager` | `0x454950` | `src/graphwar_life_manager.rs:114` |
| `set_alive` | `GraphwarLifeManager` | `0x454b40` | `src/graphwar_life_manager.rs:109` |

### graphwar_lobby_control（1 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `new` | `GraphwarLobbyControl` | `0x3ef990` | `src/graphwar_lobby_control.rs:28` |

### graphwar_local_player_manager（3 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `handle_player_info` | `GraphwarLocalPlayerManager` | `0x519f40` | `src/graphwar_local_player_manager.rs:107` |
| `handle_connected_to_server` | `GraphwarLocalPlayerManager` | `0x51a570` | `src/graphwar_local_player_manager.rs:76` |
| `handle_entity_removed_event` | `GraphwarLocalPlayerManager` | `0x51a610` | `src/graphwar_local_player_manager.rs:146` |

### graphwar_logger（1 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `new` | `GraphwarLogger` | `0x44dd60` | `src/graphwar_logger.rs:44` |

### graphwar_long_press_animation（1 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `draw` | `GraphwarLongPressAnimation` | `0x4d8100` | `src/graphwar_long_press_animation.rs:52` |

### graphwar_mode_manager（2 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `set_time_mode` | `GraphwarModeManager` | `0x518530` | `src/graphwar_mode_manager.rs:113` |
| `send_all_info_events` | `GraphwarModeManager` | `0x5185a0` | `src/graphwar_mode_manager.rs:132` |

### graphwar_name_manager（3 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `send_all_info_events` | `GraphwarNameManager` | `0x518f10` | `src/graphwar_name_manager.rs:69` |
| `handle_entity_removed_event` | `GraphwarNameManager` | `0x519030` | `src/graphwar_name_manager.rs:79` |
| `set_name` | `GraphwarNameManager` | `0x519350` | `src/graphwar_name_manager.rs:57` |

### graphwar_obstacle_manager（8 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `draw_circle` | `GraphwarObstacleData` | `0x3f11e0` | `src/graphwar_obstacle_manager.rs:89` |
| `is_obstacle` | `GraphwarObstacleManager` | `0x3f15b0` | `src/graphwar_obstacle_manager.rs:89` |
| `add_obstacle` | `GraphwarObstacleManager` | `0x3f17a0` | `src/graphwar_obstacle_manager.rs:258` |
| `clear_obstacles` | `GraphwarObstacleManager` | `0x3f19a0` | `src/graphwar_obstacle_manager.rs:252` |
| `destroy_obstacle` | `GraphwarObstacleManager` | `0x3f1b30` | `src/graphwar_obstacle_manager.rs:263` |
| `handle_tick_event` | `GraphwarObstacleManager` | `0x3f1d30` | `src/graphwar_obstacle_manager.rs:295` |
| `queue_destroy_obstacle` | `GraphwarObstacleManager` | `0x3f20f0` | `src/graphwar_obstacle_manager.rs:269` |
| `new` | `GraphwarObstacleManager` | `0x3f2360` | `src/graphwar_obstacle_manager.rs:208` |

### graphwar_path_calculator（1 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `calculate_paths` | `GraphwarPathCalculator` | `0x467530` | `src/graphwar_path_calculator.rs:45` |

### graphwar_plane（5 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `draw` | `GraphwarPlane` | `0x4b5df0` | `src/graphwar_plane.rs:84` |
| `init` | `GraphwarPlane` | `0x4b7380` | `src/obstacle_drawer.rs:37` |
| `ready` | `GraphwarPlane` | `0x4b7a70` | `src/graphwar_plane.rs:218` |
| `process` | `GraphwarPlane` | `0x4b83f0` | `src/graphwar_plane.rs:254` |
| `obstacle_partial_update_event` | `GraphwarPlane` | `0x4be3e0` | `src/graphwar_plane.rs:174` |

### graphwar_plane_pos_manager（6 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `get_position` | `GraphwarPlanePosManager` | `0x3c62b0` | `src/graphwar_plane_pos_manager.rs:116` |
| `set_position` | `GraphwarPlanePosManager` | `0x3c64c0` | `src/graphwar_plane_pos_manager.rs:111` |
| `get_all_positions` | `GraphwarPlanePosManager` | `0x3c66a0` | `src/graphwar_plane_pos_manager.rs:120` |
| `send_all_info_events` | `GraphwarPlanePosManager` | `0x3c6a10` | `src/graphwar_plane_pos_manager.rs:133` |
| `handle_entity_removed_event` | `GraphwarPlanePosManager` | `0x3c6b40` | `src/graphwar_plane_pos_manager.rs:142` |
| `new` | `GraphwarPlanePosManager` | `0x3c6d30` | `src/graphwar_plane_pos_manager.rs:81` |

### graphwar_play_screen_control（9 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `add_tie_icon` | `GraphwarPlayScreenControl` | `0x3d9000` | `src/graphwar_play_screen_control.rs:265` |
| `enable_replay_buttons` | `GraphwarPlayScreenControl` | `0x3d9b50` | `src/graphwar_play_screen_control.rs:591` |
| `disable_replay_buttons` | `GraphwarPlayScreenControl` | `0x3d9e40` | `src/graphwar_play_screen_control.rs:605` |
| `update_end_game_pop_up` | `GraphwarPlayScreenControl` | `0x3da130` | `src/graphwar_play_screen_control.rs:119` |
| `add_player_victory_icon` | `GraphwarPlayScreenControl` | `0x3db3e0` | `src/graphwar_play_screen_control.rs:233` |
| `update_names_button_texture` | `GraphwarPlayScreenControl` | `0x3dc470` | `src/graphwar_play_screen_control.rs:625` |
| `update_view_function_button_texture` | `GraphwarPlayScreenControl` | `0x3dc630` | `src/graphwar_play_screen_control.rs:619` |
| `new` | `GraphwarPlayScreenControl` | `0x3dc7f0` | `src/graphwar_play_screen_control.rs:71` |
| `process` | `GraphwarPlayScreenControl` | `0x3dcbb0` | `src/graphwar_play_screen_control.rs:275` |

### graphwar_player_manager（3 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `send_all_info_events` | `GraphwarPlayerManager` | `0x455160` | `src/graphwar_player_manager.rs:91` |
| `handle_entity_removed_event` | `GraphwarPlayerManager` | `0x455250` | `src/graphwar_player_manager.rs:120` |
| `new` | `GraphwarPlayerManager` | `0x455410` | `src/graphwar_player_manager.rs:36` |

### graphwar_player_screen_control（8 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `load_items` | `GraphwarPlayerScreenControl` | `0x4f57d0` | `src/graphwar_player_screen_control.rs:113` |
| `hat_button_pressed` | `GraphwarPlayerScreenControl` | `0x4f77a0` | `src/graphwar_player_screen_control.rs:131` |
| `face_button_pressed` | `GraphwarPlayerScreenControl` | `0x4f7870` | `src/graphwar_player_screen_control.rs:127` |
| `skin_button_pressed` | `GraphwarPlayerScreenControl` | `0x4f7940` | `src/graphwar_player_screen_control.rs:118` |
| `update_buttons_background` | `GraphwarPlayerScreenControl` | `0x4f8050` | `src/graphwar_player_screen_control.rs:230` |
| `lock` | `GraphwarPlayerScreenControl` | `0x4f8850` | `src/graphwar_player_screen_control.rs:252` |
| `unlock` | `GraphwarPlayerScreenControl` | `0x4f8990` | `src/graphwar_player_screen_control.rs:268` |
| `pending` | `GraphwarPlayerScreenControl` | `0x4f8ad0` | `src/graphwar_player_screen_control.rs:260` |

### graphwar_rank_manager（4 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `send_all_info_events` | `GraphwarRankManager` | `0x454d80` | `src/graphwar_rank_manager.rs:73` |
| `handle_entity_removed_event` | `GraphwarRankManager` | `0x454e80` | `src/graphwar_rank_manager.rs:83` |
| `new` | `GraphwarRankManager` | `0x454f30` | `src/graphwar_rank_manager.rs:33` |
| `set_rank` | `GraphwarRankManager` | `0x455090` | `src/graphwar_rank_manager.rs:61` |

### graphwar_remote_event_handler（3 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `handle_client_remote_event` | `GraphwarRemoteEventHandler` | `0x3dee00` | `src/graphwar_remote_event_handler.rs:143` |
| `handle_server_remote_event` | `GraphwarRemoteEventHandler` | `0x3e2830` | `src/graphwar_remote_event_handler.rs:444` |
| `is_leader` | `GraphwarRemoteEventHandler` | `0x3e5910` | `src/graphwar_remote_event_handler.rs:135` |

### graphwar_replay_control（1 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `process` | `GraphwarReplayScreenControl` | `0x4c6f40` | `src/graphwar_replay_control.rs:100` |

### graphwar_replay_player（8 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `toggle_pause` | `GraphwarReplayPlayer` | `0x3d6080` | `src/graphwar_replay_player.rs:244` |
| `inject_events` | `GraphwarReplayPlayer` | `0x3d61a0` | `src/graphwar_replay_player.rs:210` |
| `go_to_next_checkpoint` | `GraphwarReplayPlayer` | `0x3d68b0` | `src/graphwar_replay_player.rs:181` |
| `go_to_first_checkpoint` | `GraphwarReplayPlayer` | `0x3d6a40` | `src/graphwar_replay_player.rs:151` |
| `go_to_previous_checkpoint` | `GraphwarReplayPlayer` | `0x3d6bb0` | `src/graphwar_replay_player.rs:162` |
| `pause` | `GraphwarReplayPlayer` | `0x3d7270` | `src/graphwar_replay_player.rs:249` |
| `process` | `GraphwarReplayPlayer` | `0x3d7380` | `src/graphwar_replay_player.rs:78` |
| `is_paused` | `GraphwarReplayPlayer` | `0x3d7630` | `src/graphwar_replay_player.rs:256` |

### graphwar_root_node（10 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `ready` | `GraphwarRootNode` | `0x3a2e10` | `src/graphwar_root_node.rs:1302` |
| `ready` | `GraphwarRootNode` | `0x3a5660` | `src/graphwar_root_node.rs:1338` |
| `process` | `GraphwarRootNode` | `0x3a5760` | `src/graphwar_root_node.rs:635` |
| `purchase_denied` | `GraphwarRootNode` | `0x3afb00` | `src/graphwar_root_node.rs:892` |
| `check_save_level` | `GraphwarRootNode` | `0x3afcf0` | `src/graphwar_root_node.rs:656` |
| `purchase_confirmed` | `GraphwarRootNode` | `0x3afe90` | `src/graphwar_root_node.rs:868` |
| `get_media_storage_path` | `GraphwarRootNode` | `0x3b00d0` | `src/graphwar_root_node.rs:904` |
| `process_button_pressed` | `GraphwarRootNode` | `0x3b0830` | `src/graphwar_root_node.rs:225` |
| `request_permissions_result` | `GraphwarRootNode` | `0x3b4ec0` | `src/graphwar_root_node.rs:861` |
| `from_arg_matches_mut` | `Args` | `0x3bd640` | `/home/lucas/.cargo/registry/src/index.crates.io-1949cf8c6b5b557f/clap_builder-4.5.11/src/parser/error.rs:32` |

### graphwar_server_broker_handler（2 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `stop` | `GraphwarServerBrokerHandler` | `0x4586d0` | `src/graphwar_server_broker_handler.rs:90` |
| `process` | `GraphwarServerBrokerHandler` | `0x4588d0` | `src/graphwar_server_broker_handler.rs:98` |

### graphwar_server_connection_handler（6 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `forward_event` | `GraphwarServerConnectionHandler` | `0x45a560` | `src/graphwar_server_connection_handler.rs:350` |
| `handle_clear_bans_request_event` | `GraphwarServerConnectionHandler` | `0x45a6b0` | `src/graphwar_server_connection_handler.rs:247` |
| `handle_connection_removed_event` | `GraphwarServerConnectionHandler` | `0x45a7b0` | `src/graphwar_server_connection_handler.rs:224` |
| `forward_connection_specific_event` | `GraphwarServerConnectionHandler` | `0x45aab0` | `src/graphwar_server_connection_handler.rs:326` |
| `handle_ban_connection_request_event` | `GraphwarServerConnectionHandler` | `0x45ad30` | `src/graphwar_server_connection_handler.rs:233` |
| `tick` | `GraphwarServerConnectionHandler` | `0x45b020` | `src/graphwar_server_connection_handler.rs:206` |

### graphwar_setup_control（14 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `clear_state` | `GraphwarSetupControl` | `0x4c1ae0` | `src/graphwar_texture_loader.rs:145` |
| `update_name` | `GraphwarSetupControl` | `0x4c1e40` | `src/graphwar_setup_control.rs:178` |
| `update_rank` | `GraphwarSetupControl` | `0x4c2140` | `src/graphwar_setup_control.rs:187` |
| `on_text_change` | `GraphwarSetupControl` | `0x4c27f0` | `src/graphwar_setup_control.rs:462` |
| `is_leader_local` | `GraphwarSetupControl` | `0x4c2b90` | `src/graphwar_setup_control.rs:310` |
| `update_soldiers` | `GraphwarSetupControl` | `0x4c2ef0` | `src/graphwar_setup_control.rs:202` |
| `on_chat_submitted` | `GraphwarSetupControl` | `0x4c44b0` | `src/graphwar_setup_control.rs:494` |
| `force_title_update` | `GraphwarSetupControl` | `0x4c4850` | `src/graphwar_setup_control.rs:474` |
| `connect_entry_buttons` | `GraphwarSetupControl` | `0x4c4c20` | `src/graphwar_setup_control.rs:257` |
| `ready` | `GraphwarSetupControl` | `0x4cf670` | `src/graphwar_setup_control.rs:652` |
| `ready` | `GraphwarSetupControl` | `0x4d1f10` | `src/graphwar_setup_control.rs:728` |
| `ready` | `GraphwarSetupControl` | `0x4d2600` | `src/graphwar_setup_control.rs:793` |
| `ready` | `GraphwarSetupControl` | `0x4d2f70` | `src/graphwar_setup_control.rs:772` |
| `process` | `GraphwarSetupControl` | `0x4d3180` | `src/graphwar_setup_control.rs:100` |

### graphwar_shot_calculator（1 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `calculate_shot_results` | `GraphwarShotCalculator` | `0x3c2bc0` | `src/graphwar_shot_calculator.rs:181` |

### graphwar_soldier_manager（3 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `send_all_info_events` | `GraphwarSoldierManager` | `0x455570` | `src/graphwar_soldier_manager.rs:87` |
| `handle_entity_removed_event` | `GraphwarSoldierManager` | `0x4556d0` | `src/graphwar_soldier_manager.rs:105` |
| `new` | `GraphwarSoldierManager` | `0x455760` | `src/graphwar_soldier_manager.rs:35` |

### graphwar_target_manager（3 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `subscribe_to_events_event_handler` | `GraphwarTargetManager` | `0x465780` | `src/graphwar_target_manager.rs:74` |
| `subscribe_to_events_event_handler` | `GraphwarTargetManager` | `0x465870` | `src/graphwar_target_manager.rs:84` |
| `new` | `GraphwarTargetManager` | `0x465910` | `src/graphwar_target_manager.rs:35` |

### graphwar_team_manager（6 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `add_to_team` | `GraphwarTeamManager` | `0x3c17d0` | `src/graphwar_team_manager.rs:89` |
| `remove_from_team` | `GraphwarTeamManager` | `0x3c1980` | `src/graphwar_team_manager.rs:96` |
| `send_all_info_events` | `GraphwarTeamManager` | `0x3c1cf0` | `src/graphwar_team_manager.rs:127` |
| `handle_entity_removed_event` | `GraphwarTeamManager` | `0x3c1f40` | `src/graphwar_team_manager.rs:139` |
| `new` | `GraphwarTeamManager` | `0x3c1fc0` | `src/graphwar_team_manager.rs:63` |
| `get_team` | `GraphwarTeamManager` | `0x3c2120` | `src/graphwar_team_manager.rs:103` |

### graphwar_tick_handler（4 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `get_time_to_tick` | `GraphwarTickHandler` | `0x519450` | `/rustc/ac68faa20c58cbccd01ee7208bf3b6e93a7d7f96/library/core/src/time.rs:201` |
| `get_fractional_tick` | `GraphwarTickHandler` | `0x519530` | `/rustc/ac68faa20c58cbccd01ee7208bf3b6e93a7d7f96/library/core/src/time.rs:201` |
| `handle_connected_to_server_event` | `GraphwarTickHandler` | `0x519630` | `src/graphwar_tick_handler.rs:125` |
| `tick` | `GraphwarTickHandler` | `0x519840` | `src/graphwar_tick_handler.rs:76` |

### graphwar_turn_manager（13 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `get_current_turn_players` | `GraphwarTurnData` | `0x4627c0` | `src/graphwar_turn_manager.rs:80` |
| `get_current_turn_soldiers` | `GraphwarTurnData` | `0x4628d0` | `src/graphwar_turn_manager.rs:98` |
| `get_turn_mode` | `GraphwarTurnManager` | `0x462c10` | `src/graphwar_turn_manager.rs:172` |
| `set_turn_mode` | `GraphwarTurnManager` | `0x462d20` | `src/graphwar_turn_manager.rs:159` |
| `get_end_of_turn_tick` | `GraphwarTurnManager` | `0x462ec0` | `src/graphwar_turn_manager.rs:406` |
| `send_all_info_events` | `GraphwarTurnManager` | `0x462fe0` | `src/graphwar_turn_manager.rs:410` |
| `set_end_of_turn_tick` | `GraphwarTurnManager` | `0x463170` | `src/graphwar_turn_manager.rs:366` |
| `get_current_turn_players` | `GraphwarTurnManager` | `0x463340` | `src/graphwar_turn_manager.rs:336` |
| `get_current_turn_soldiers` | `GraphwarTurnManager` | `0x463460` | `src/graphwar_turn_manager.rs:340` |
| `handle_entity_removed_event` | `GraphwarTurnManager` | `0x463580` | `src/graphwar_turn_manager.rs:423` |
| `new` | `GraphwarTurnManager` | `0x463790` | `src/graphwar_turn_manager.rs:133` |
| `set_turn` | `GraphwarTurnManager` | `0x4638f0` | `src/graphwar_turn_manager.rs:379` |
| `next_turn` | `GraphwarTurnManager` | `0x463da0` | `src/graphwar_turn_manager.rs:261` |

### graphwar_video_writer（3 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `write_video` | `GraphwarVideoWriter` | `0x4f0610` | `src/graphwar_video_writer.rs:154` |
| `new` | `GraphwarVideoWriter` | `0x4f0bb0` | `src/graphwar_video_writer.rs:61` |
| `add_frame` | `GraphwarVideoWriter` | `0x4f0e20` | `src/graphwar_video_writer.rs:125` |

### math_function（5 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `remove_offset` | `MathFunction` | `0x4eb86a` | `src/math_function.rs:52` |
| `to_string_recursive` | `MathFunction` | `0x4eccb3` | `src/math_function.rs:285` |
| `new` | `MathFunction` | `0x4ed670` | `src/math_function.rs:75` |
| `mutate_fine_tune` | `FunctionRandomizer` | `0x4ee720` | `src/math_function.rs:452` |
| `mutate_function` | `FunctionRandomizer` | `0x748000` | `/rustc/ac68faa20c58cbccd01ee7208bf3b6e93a7d7f96/library/core/src/slice/index.rs:1020` |

### obstacle_drawer（1 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `update` | `ObstacleDrawer` | `0x3ee190` | `src/obstacle_drawer.rs:51` |

### player_showcase（4 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `draw` | `PlayerShowcase` | `0x4e5400` | `src/player_showcase.rs:72` |
| `ready` | `PlayerShowcase` | `0x4e6480` | `src/player_showcase.rs:18` |
| `process` | `PlayerShowcase` | `0x4e68f0` | `src/player_showcase.rs:59` |
| `on_text_change` | `PlayerShowcase` | `0x4efd70` | `src/player_showcase.rs:31` |

### polish_notation_converter（1 个）

| 方法 | 类型 | x86 地址 | 源位置 |
|---|---|---|---|
| `reorder_recursive` | `PolishNotationConverter` | `0x4f5450` | `src/polish_notation_converter.rs:36` |

**合计 327 个**（去重后；不含 `歧义` 171 与 `未知` 260，那两类见 TSV）。

---

## 22. `graphwar_module_container.rs` 全解：容器是 `HashMap<TypeId, Rc<dyn Any>>`，不是"按偏移持有 manager"（2026-11）

> **本节解决什么**：这是剩下最大的单模块（**68 个函数**，`§18` A 表），此前
> `docs/02` §14 / §17、`docs/149` 都写「未实现」，且**多处文档假定它是"按固定偏移
> 持有 25 个 manager 的结构体"**（例如把 `graphwar_lan_vbox` 的 `+0x128` / `+0x240`、
> `GraphwarRootNode` 的 `+0x16a0` / `+0x16a8` 当成"容器的字段"）。
> 本节用两侧反汇编把这条假定**否掉**，并给出：容器真身（1 个字段 / 3 个方法 /
> 68 个单态化）、25 个被注册模块的真名与尺寸、三处装配点、以及为什么
> `panic::Location` 在这模块上几乎全哑。
>
> **地址口径**：一律 **ELF vaddr**；Ghidra/REA 地址 = 本地址 + `0x100000`（只加一次）。
> 两个二进制都是 **2.0.60**：
>
> * **arm64**（Android，未 strip，`.symtab` 有 18793 个 `FUNC`，本模块全部类型名的来源）；
> * **x86-64**（Linux Steam，stripped，`0x100000` 偏移的落点）。
>
> 2024-07-30 版只在**方法名**上被引用（`add_module` / `get_module` / `get_module_wk`），
> 它的地址与 2.0.60 不可混用（`§18` 的口径）。

### 22.1 一页结论

| 项 | 结果 | 档位 |
|---|---|---|
| 类型本体 | `pub struct GraphwarModuleContainer { modules: HashMap<TypeId, Rc<dyn Any>> }`，**48 字节、一个字段** | **观测** |
| 方法数 | **3 个泛型方法**：`add_module` / `get_module` / `get_module_wk` | **观测**（2024 符号表 + 两侧反汇编） |
| 68 个函数 | 25 + 23 + 20 个**单态化**，三块各自等距且**背靠背** | **观测** |
| 有没有 `init` / `process` | **没有**。装配在调用者：`GraphwarGameClient::new` 22 条、`game_server_thread` 20 条、`GraphwarBackend::start_*` 1 条 ×2 | **观测** |
| "各 manager 在 `+0xNN`" | **不成立**。容器里只有 `TypeId` 键，没有偏移 | **观测**（否定结论） |
| 注册的模块数 | **25**（另有第 26 个 `Rc<RefCell<_>>` 型 `GraphwarEventQueue` **不**注册） | **观测** |
| `panic::Location` | `add_module`/`get_module` **零锚**；`get_module_wk` 只有 **1 个**（`30:28`，20 个单态化共用） | **观测** |
| x86 地址 | **全部 68 个已定名**（本节 §22.3 表），主证据是 `get_module_wk` 的 `Location` 锚 + 三块等距 + 装配点调用序 | **观测** |
| 原版源码行号 | 只有 `30:28` 一个（且是 `RefCell::borrow` 的 `#[track_caller]` 传下来的） | **推断**（行号本身无法直接复核） |

**为什么这条结论重要**：它一次性回答了"全局对象叫什么、多大、放哪"——
25 个 manager 的**类型名 + 尺寸 + 三个入口地址**（§22.3）可以直接被别的模块引用；
`graphwar_event_queue` 不在此列这件事本身也是证据（它挂在别处，`未知`）。

### 22.2 复算方法（三路证据，缺一路都不够）

1. **方法名 + 单态化个数**（两版符号表都量，`§18`）：

   ```text
   python3 tools/symtab_dump.py methods graphwar_module_container
   → GraphwarModuleContainer: add_module / get_module / get_module_wk

   # 分项计数（三方各跑一遍；注意 `grep -c FUNC` 会多算一条
   # drop_in_place<Weak<RefCell<GraphwarModuleContainer>>>）
   readelf -sW <so> | grep graphwar_module_container | grep FUNC \
     | grep -oE '(10add_module|10get_module|13get_module_wk)' | sort | uniq -c
   ```

   | 二进制 | `add_module` | `get_module` | `get_module_wk` | 合计 |
   |---|---|---|---|---|
   | x86 2024-07-30（未 strip） | 24 | 23 | 19 | **66**（= `§18` A 表的 66） |
   | arm64 2.0.60（未 strip） | 25 | 23 | 20 | **68** |
   | x86 2.0.60（stripped） | 25 | 23 | 20 | **68**（本节 §22.2 第 3 步量的） |

   ⇒ 「68 个函数」是 **2.0.60** 的数字；2024 版是 **66**，两年里**多注册 1 个模块、
   多要 1 个弱句柄**。究竟哪一型新增：`未知`（本表没做跨版本逐型对齐）。
   ⚠️ 仓库里那句「2024 版符号表显示本模块有 68 个函数」是**旧误记**，
   `§18` A 表一直写着 66。
2. **每个 `add_module` 属于哪个型**（arm64 有名字，x86 没有）：

   ```text
   # 函数体形如：ldr q0,[TypeId] → adrp/add x3,<vtable> → bl HashMap::insert
   llvm-objdump -d --no-show-raw-insn --start-address=0x49e520 --stop-address=0x49e5f4 <arm64 so>
   # vtable 第 0 字的 R_AARCH64_RELATIVE addend =
   #   drop_in_place<core::cell::RefCell<graphwarrust::<module>::<Type>>>
   readelf -rW <arm64 so> | grep 858aa8      # → 4b21b8 等
   ```

   `drop_in_place` 的名字**直接给出类型**；第 2 字 = `size_of::<RefCell<M>>()`。
   注意 LLVM 会**合并**同尺寸、同形状的 drop glue（`GraphwarRankManager` /
   `GraphwarSoldierManager` / `GraphwarPlayerManager` 三个函数体里都指向
   `drop_in_place<…RankManager…>`），所以必须再用**调用点的构造函数**复核：
   每个 `add_module` 前面那条 `bl` 就是 `<Type>::new`。
3. **x86 侧定址**（`Location` 锚 + 结构）：

   ```text
   # (a) 找到本模块唯一的 Location 记录 {file ptr,len=32,line=30,col=28}
   #     → x86 .data.rel.ro 0x9586b8；谁 lea 它，谁就是 get_module_wk
   #     → 恰好 20 个，0x46c5a0 起、步长 0x220（544）
   # (b) 往低地址按下表展开，得到 add/get 两块
   #     add 25×160 = 0x4694f0..0x46a3f0
   #     get 23×368 = 0x46a490..0x46c430
   # (c) 给 25 个 add_module 定名：读 GraphwarGameClient::new（0x517690）与
   #     服务端线程（0x4500c0）里的调用序，与 arm64 的调用序逐位对齐；
   #     再用 vtable 的 size 字（= size_of::<RefCell<M>>）逐个校验
   ```

   (c) 的校验是**逐位相等**的：两侧的 22/20 条调用序给出的尺寸序列完全相同
   （`80,120,72,80,80,32,304,40,80,40,80,88,40,80,40,176,80,80,56,80,128,80`），
   这是"x86 名字没有对错位"的硬证据。

### 22.3 25 个被注册的模块（真名 / 尺寸 / 六个入口）

`size` = `size_of::<M>()` = vtable 第 2 字 − 8（`RefCell` 借用标志占 8 字节）。
`—` 表示**该型没有这个单态化**（不是数据缺失）。

| 类型 | 原版模块 | `size` | arm64 `add` | arm64 `get` | arm64 `wk` | x86 `add` | x86 `get` | x86 `wk` |
|---|---|---|---|---|---|---|---|---|
| `GraphwarModeManager` | `graphwar_mode_manager` | 32 | `0x49e520` | `0x4a0754` | `0x4a5070` | `0x469a90` | `0x46abc0` | `0x46e140` |
| `GraphwarTickHandler` | `graphwar_tick_handler` | 72 | `0x49e870` | `0x4a0ab4` | `0x4a34c4` | `0x469810` | `0x46aa50` | `0x46d040` |
| `GraphwarPlayerManager` | `graphwar_player_manager` | 72 | `0x49f260` | `0x4a0244` | `0x4a3c50` | `0x469f90` | `0x46a490` | `0x46d8c0` |
| `GraphwarSoldierManager` | `graphwar_soldier_manager` | 72 | `0x49f18c` | `0x4a1b94` | `0x4a2d38` | `0x46a170` | `0x46a770` | `0x46e580` |
| `GraphwarTeamManager` | `graphwar_team_manager` | 32 | `0x49f4dc` | `0x4a0fc4` | `0x4a43dc` | `0x469770` | `0x46b8b0` | `0x46e7a0` |
| `GraphwarTurnManager` | `graphwar_turn_manager` | 32 | `0x49f900` | `0x49fd34` | `0x4a2fbc` | `0x46a030` | `0x46b740` | `0x46ce20` |
| `GraphwarLifeManager` | `graphwar_life_manager` | 72 | `0x49eaec` | `0x4a1324` | `0x4a48e4` | `0x469b30` | `0x46c2c0` | `0x46d6a0` |
| `GraphwarEffectManager` | `graphwar_effect_manager` | 72 | `0x49f0b8` | `0x49f9d4` | `0x4a2328` | `0x469630` | `0x46a600` | `0x46cc00` |
| `GraphwarTargetManager` | `graphwar_target_manager` | 72 | `0x49f408` | `0x4a1d44` | `0x4a4158` | `0x46a350` | `0x46c150` | `0x46ee00` |
| `GraphwarNameManager` | `graphwar_name_manager` | 72 | `0x49ec94` | `0x4a1174` | `0x4a3ed4` | `0x46a2b0` | `0x46ba20` | `0x46df20` |
| `GraphwarColorManager` | `graphwar_color_manager` | 120 | `0x49e6c8` | `0x4a1684` | `0x4a20a4` | `0x469590` | `0x46b5d0` | `0x46dd00` |
| `GraphwarRankManager` | `graphwar_rank_manager` | 72 | `0x49ef10` | `0x49fee4` | `0x4a2ab4` | `0x469ef0` | `0x46bfe0` | `0x46e360` |
| `GraphwarPlanePosManager` | `graphwar_plane_pos_manager` | 24 | `0x49efe4` | `0x4a0904` | `0x4a25ac` | `0x46a0d0` | `0x46ad30` | `0x46c9e0` |
| `GraphwarFunctionManager` | `graphwar_function_manager` | 32 | `0x49ea18` | `0x4a1834` | `0x4a39cc` | `0x469db0` | `0x46bb90` | `0x46e9c0` |
| `GraphwarGameStateManager` | `graphwar_game_state_manager` | 296 | `0x49ee3c` | `0x4a0094` | `0x4a3748` | `0x46a210` | `0x46be70` | `0x46c7c0` |
| `GraphwarGraphicsManager` | `graphwar_graphics_manager` | 168 | `0x49e944` | `0x49fb84` | `0x4a4dec` | `0x4698b0` | `0x46a8e0` | `0x46d480` |
| `GraphwarEntityEffectManager` | `graphwar_entity_effect_manager` | 72 | `0x49ebc0` | — | `0x4a2830` | `0x469d10` | — | `0x46dae0` |
| `GraphwarComputerPlayerManager` | `graphwar_computer_player_manager` | 72 | `0x49e5f4` | `0x4a0e14` | `0x4a4660` | `0x469e50` | `0x46b460` | `0x46c5a0` |
| `FunctionHistoryRecorder` | `function_history_recorder` | 48 | `0x49ed68` | `0x4a03f4` | — | `0x469bd0` | `0x46b010` | — |
| `GraphwarObstacleManager` | `graphwar_obstacle_manager` | 80 | `0x49f82c` | `0x4a14d4` | `0x4a4b68` | `0x46a3f0` | `0x46bd00` | `0x46ebe0` |
| `GraphwarLocalPlayerManager` | `graphwar_local_player_manager` | 64 | `0x49f334` | `0x4a0c64` | — | `0x4694f0` | `0x46c430` | — |
| `GraphwarClientConnectionHandler` | `graphwar_client_connection_handler` | 112 | `0x49f758` | `0x4a05a4` | — | `0x469950` | `0x46b180` | — |
| `GraphwarServerConnectionHandler` | `graphwar_server_connection_handler` | 128 | `0x49f684` | `0x4a1ef4` | — | `0x4696d0` | `0x46b2f0` | — |
| `GraphwarBanList` | `graphwar_ban_list` | 96 | `0x49e79c` | — | `0x4a3240` | `0x4699f0` | — | `0x46d260` |
| `GraphwarGameRecorder` | `graphwar_game_recorder` | 56 | `0x49f5b0` | `0x4a19e4` | — | `0x469c70` | `0x46aea0` | — |

**覆盖关系的含义**（这三条是 §22.2 三路证据的**交集**，`tests/` 逐条断言）：

* 25 个 `add` = 全部；
* 23 个 `get` = 25 − {`GraphwarBanList`, `GraphwarEntityEffectManager`}（只用弱引用取）；
* 20 个 `wk` = 25 − {`FunctionHistoryRecorder`, `GraphwarLocalPlayerManager`,
  `GraphwarClientConnectionHandler`, `GraphwarServerConnectionHandler`,
  `GraphwarGameRecorder`}（只被强持有，从不需要弱句柄）。

**尺寸分布**（arm64 实测，也是指纹）：`72 × 10`、`32 × 4`、其余 11 个型各不相同
（24 / 48 / 56 / 64 / 80 / 96 / 112 / 120 / 128 / 168 / 296）。
10 个同为 72 字节的 manager 说明它们结构同形（若干 `Rc` + 小状态），
`0x128` 级别的大结构**一个都没有**。

### 22.4 68 个函数的块结构 + 装配点

| 方法 | 个数 | arm64 块（首 / 步长 / 尾） | x86 块（首 / 步长 / 尾） |
|---|---|---|---|
| `add_module` | 25 | `0x49e520` / `212` / `0x49f9d4` | `0x4694f0` / `160` / `0x46a490` |
| `get_module` | 23 | `0x49f9d4` / `432` / `0x4a20a4` | `0x46a490` / `368` / `0x46c5a0` |
| `get_module_wk` | 20 | `0x4a20a4` / `644` / — | `0x46c5a0` / `544` / — |

三块**首尾相接、零空隙**（`add` 的块尾 == `get` 的块首，依此类推），
两侧都是如此。这条把"68 个孤立地址"变成"一条链"，`tests/graphwar_module_container.rs`
用它反查整张表（块内任何一位抄错都会立刻红）。

**装配点**（容器自己没有 `init`，25 个 `add_module` 由这些调用者发出）：

| 调用者 | arm64 | x86 | `add_module` 条数 |
|---|---|---|---|
| `GraphwarGameClient::new` | `0x409c70` | `0x517690` | **22** |
| `graphwar_game_server::game_server_thread` | `0x483574` | `0x4500c0` | **20** |
| `GraphwarBackend::start_*`（两条孪生单态化） | `0x407848` / `0x407b9c` | `0x515590` / `0x5159a0` | 1 + 1（都是 `GraphwarGameRecorder`） |

`22 + 20 − 18（交集）+ 1 = 25`：两个装配点的**并集**是 24 型，
唯一只由 backend 注册的是 `GraphwarGameRecorder`。

**这与 `docs/16-client.md` §17.1 的关系**：那里记「`0x517690` 装配 **14** 个 manager」，
是当时按"看起来像 manager 构造"的 `call` 数出来的**下限**；按本节口径
（`TypeId` + vtable 对齐）实际是 **22** 条。旧数字不删，就地更正：
**22 才对**，14 是漏数（§17.1 的其余结论不受影响）。

### 22.5 三个方法的逐指令形状

```text
add_module<M>(&mut self, module: Rc<RefCell<M>>)         x86 0x4694f0
  incq   (%rsi)                    ; Rc::clone
  movups <TypeId::of::<M>()>,%xmm0 ; 键：16 字节，来自 .rodata
  lea    <dyn Any vtable>,%rcx     ; 值：胖指针 (data, vtable)
  call   hashbrown::HashMap::insert
  ...    decq/test/decq            ; insert 的返回值（旧值）当场 drop
  decq   (%rsi)                    ; 放掉入参那份

get_module<M>(&self) -> Option<Rc<RefCell<M>>>           arm64 0x49f9d4
  ldr    x8,[x0,#0x18] ; cbz       ; RawTable.items == 0 → None（空表快路径）
  add    x0,x0,#0x20 ; bl hash_one ; RandomState 在 +0x20
  ...    探测 32 字节实体            ; sub x15,x10,x15,lsl #5
  ldp    x19,x20,[x15,#-0x10]      ; 命中：Rc<dyn Any> 胖指针
  incq   (%x19)                    ; Rc::clone
  ldp    x8,x9,[x20,#0x10]         ; vtable 第 3/4 字 = align / Any::type_id
  blr    x9                        ; 取回 TypeId::of::<RefCell<M>>() 比较值
  ...    eor/eor/orr/cbz           ; 与常量比 → 相等给 Rc，不等给 None

get_module_wk<M>(container: &Weak<RefCell<Self>>)        arm64 0x4a20a4
  ldr    x20,[x0] ; cmn x20,#1 ; b.eq →None   ; Weak::new() 的 ptr==usize::MAX 哨兵
  ldr    x8,[x20] ; cbz →None                 ; Weak::upgrade: strong == 0 → 死
  incq   (%x20)                               ; upgrade 成功：strong += 1
  ldr    x8,[x20,#0x10] ; cmp x8,#0x7fff… ; b.hs →panic_already_mutably_borrowed
  add    x8,x8,#1 ; str x8,[x20,#0x10]        ; Rc::borrow（← 30:28 的来源）
  ldr    x9,[x20,#0x30] ; cbz →None           ; items（容器基址 = x20+0x18）
  add    x0,x20,#0x38 ; bl hash_one           ; RandomState（+0x18+0x20）
  ...    同上探测 + downcast
  ...    Rc::downgrade（incq 0x8(%x19)）→ 返还 Ref
```

**签名级的两条证据**（不是猜）：

1. `get_module` 的 `self` 是**容器值**（`&Self`）——`+0x18` 读 `items`、`+0x20` 是
   `RandomState`，正是 `HashMap` 的字段序；调用点形如
   `……borrow().get_module::<X>()`（arm64 `0x39d3e4`，前一指令 `add x0,x21,#0x18`，
   `x21 = [x20+0x238]` 即某 manager 里那个 `Rc<RefCell<GraphwarModuleContainer>>` 字段）。
2. `get_module_wk` 的实参是 **`&Weak<RefCell<Self>>`**，不是 `&Rc`：
   `cmn x20,#1` 就是 `Weak::inner()` 的 `usize::MAX` 哨兵判据。
   ⇒ 各 manager 手里握的是 `Weak`（打断 container ↔ module 环），
   取弱句柄时先 `upgrade` 再 `borrow`；这也是它**必须**能 panic 的原因。

### 22.6 为什么 `panic::Location` 在这模块上全哑

* `add_module` / `get_module` **没有任何 panic 点**（无 `unwrap` / 索引 / `expect`），
  所以 2024 版符号表里它们没有 Location 锚；`fixtures/name_to_addr.tsv` 把
  68 条全标成「未知」，`docs/02` §20 的 join 也一个都没配上——**这是正确结果**，
  不是工具坏了，也不是数据残缺。
  ⚠️ 上一轮曾把 `0x46c5a0` / `0x46c7c0` / `0x46c9e0` / `0x46cc00` 当
  "`get_module_wk` 的 4 个候选"（TSV 里是 `歧义`）。重扫结果：**20 个**，
  那 4 个只是前 4 个（块间距 `0x220`），TSV 那 4 条候选**不完整**，不能当"只有 4 个"。
* `get_module_wk` 有**且仅有 1 个**锚：`src/graphwar_module_container.rs:30:28`。
  它来自 `RefCell::borrow` 的 `#[track_caller]`——`panic_already_mutably_borrowed`
  抛错时带的是**调用者**的 `Location`。所以第 30 行第 28 列就是那个 `.borrow()`
  （`推断`：行号本身无法直接复核，但"`borrow` 在泛型体里"这一点与 20 个单态化
  共用一个锚**完全一致**）。
* 于是 x86 侧的定址顺序是：**先用这唯一的锚把 20 个 `get_module_wk` 钉住**，
  再靠"三块等距 + 尺寸序列 + 装配点调用序"把另两块推出来（§22.2）。

### 22.7 剩下的未知（不装懂）

| 问题 | 档位 | 缺什么 |
|---|---|---|
| `graphwar_event_queue::GraphwarEventQueue` 也是 `Rc<RefCell<_>>`，为何**不**注册进容器 | **未知** | 需要找到它的持有者（它没有 `add_module` 单态化，说明挂在别处；容器不解释它） |
| 原版 `get_module` 返回 `Option` 还是 `Rc` + panic | **观测**（`Option`） | 反汇编里未命中走 `x0 = 0` 直接返回，无 panic 调用 ⇒ 是 `Option`；但"源码是否写了 `expect` 后被优化掉"无法排除 |
| `add_module` 对"同型重复注册"的意图（替换 vs 覆盖） | **观测**（替换） | `insert` 的返回值被 drop，行为确定；**意图**（是否期望重复）无证据 |
| 各 manager 内部字段偏移 | **不属于本模块** | 例如 `GameRecorder` 的 `Weak` 字段在 `+0x28`（`Rc` 分配 `+0x40`）、
`GraphwarRootNode` 的容器在 `+0x238`；这些要写到各自模块去 |
| 25 个型的 `new` 里各自做了什么 | **不属于本模块** | 本模块只负责"注册/取回"，构造函数在各自文件里 |

### 22.8 落码与测试

* 实现：`src/graphwar_module_container.rs`（3 个方法 + 25 型台账 + 六块几何 + 4 个装配点）。
* 验收：`tests/graphwar_module_container.rs`，17 条，全部围绕**可复算的结构**：
  块内等距 / 块间背靠背 / `slot_of` 反查唯一 / 尺寸分布 / 覆盖关系 /
  三处装配点的并集 = 25 / 容器 48 字节 / 替换语义与 drop / 弱引用生死 /
  `Weak::new()` 哨兵 / 可变借用时 panic（`30:28`）。
* ⚠️ 按 `AGENTS.md` §0.2：这些断言是**回归保护**，不是复原证据；
  本节的证据是 §22.2 那三条复算路径。

### 22.9 就地更正（旧文档里被本节推翻的四条）

按 `AGENTS.md` §0.6「文档不许虚报」——旧文不删，就地标明。

| 旧说法（出处） | 本节结论 | 证据 |
|---|---|---|
| 「`graphwar_module_container.rs`（20/1）… 无实现 / `未做`」（§14、§17 表、`docs/149`） | 已实现，档位 `观测` | 本文件 §22 + `src/graphwar_module_container.rs` + `tests/` 17 条 |
| 「2024 版符号表显示本模块有 **68** 个函数」（本模块骨架注释、`docs/HANDOVER.md`） | 2024 版是 **66**（24/23/19）；**68** 是 2.0.60（25/23/20）。`§18` A 表一直写的是 66 | §22.2 第 1 步的三行表 |
| 「`container+0x128` / `container+0x240` 是**模块槽**（在根节点的模块容器里）」（`docs/09-network.md` §10.4） | 它们是 **`GraphwarLanVBox` 自己的字段**（`docs/144-lobby-fixes.md` §1 已按 `LanVBox.lan_broadcaster` / `.server_broker_handler` 记）；容器**没有槽** | 本文件 §22.1：容器 = `HashMap<TypeId, Rc<dyn Any>>`，`add_module` 的 `self` 偏移 0 就是 `HashMap` |
| 「`0x517690` 装配 **14** 个 manager」（`docs/16-client.md` §17.1） | **22** 条 `add_module`（14 是漏数；那 14 条只是"看起来像构造 manager"的 `call`） | 本文件 §22.4：x86 `0x517690` 22 条、arm64 `0x409c70` 22 条，调用序逐位相同 |
| 「`get_module_wk` 的 x86 候选：`0x46c5a0`/`0x46c7c0`/`0x46c9e0`/`0x46cc00`（4 个，`歧义`）」（`fixtures/name_to_addr.tsv`） | **20 个**：`0x46c5a0 + i×0x220`；那 4 个只是前 4 个，TSV 那 4 条**不完整**（不可当"只有 4 个"） | 本文件 §22.2 第 3 步：Location 记录 `0x9586b8` 的引用者恰好 20 个 |

⚠️ 同样地，`docs/02` §8 表里本模块「68 个归属函数 / 311 个引用点」是**旧口径**
（`fixtures/module_funcs.tsv` 的 panic 串启发式），与本节的 68（= 25+23+20 个**单态化**）
**数字碰巧相同但含义不同**：前者是"函数体里出现该模块 panic 串"，后者是符号表里
属于该模块的 `FUNC`。别把两个 68 混用。

---

## 34. 名字匹配三表的过程记录（第 34–40 节）—— 已整体搬入 archive，这里只留索引

> 2026-11-08 搬迁，**内容未改、节号不变**：原第 34–40 节（7 节 / 1,869 行 / 搬迁前第 2800–4668 行）
> 现在在 [`archive/157-name-matching.md`](archive/157-name-matching.md)（第 23–33 节本来就是空号，沿用原编号，不重排）。

| 节（在 [`157`](archive/157-name-matching.md) 里） | 那一节回答了 |
|---|---|
| `157` §34 | `weak_caller` 是 **crate 内模块**（27 个 direct 符号）、**39 个单态化 = 2 个泛型方法 × 26 个类型** ⇒ 计入 `other`，作废 §17.2 的"第三方依赖"读法 |
| `157` §35–§36 | 没有 `Location` 锚的那 **970** 个怎么跨架构匹配；多候选定夺与无候选归因 |
| `157` §37–§38 | Windows 2.0.60 `graphwarrust.dll` 把可定名从 325 提到 **351**；三向匹配的天花板 **2,034**，之外只值 ≈42 个 |
| `157` §39–§40 | 符号名判据统一；无名函数 **179**（138 个能给出源函数名 + 41 个只到角色/未知） |

**数字结论留在主文档**（其余全是过程与逐函数证据）：并集 **351** 个地址、**527 内 348**
（索引见 §20/§21 与 [`149-coverage-matrix.md`](149-coverage-matrix.md)）；`sym_match` 复算的
**762** 唯一匹配（unique 681 + weak 81）、**落地 819/1300 = 63.0%** 与"327 单表"的差别在 `157` §40.2。

⚠ **63.0% 的口径是"名字落地率"，不是准确率**。用入库夹具可直接复算（`confidence` 是第 5 列）：
```bash
grep -v '^#' fixtures/sym_match.tsv | tail -n +2 \
  | awk -F'\t' '$5!="none" && $5!="multi"' | wc -l    # 819 = 681 unique + 81 weak + 33 split + 24 merge
grep -v '^#' fixtures/sym_match.tsv | tail -n +2 | wc -l   # 1300 ⇒ 819/1300 = 63.0%
```
**它不能当"匹配器有多准"引用**，更不能和顺序证据的 79% 混着用 —— 那个 79% 是**块内 / 族内**性质，
按域拆开的现值见 §35.12b（族内 84% / 族外 11%）。

## 35. 没有 `Location` 的 12,736 个函数：结构身份指纹 —— **引用口径：留出半 top-1 76.4%（预注册 `scal=0.25`）/ 78.2%（并列桶最高）**；纯结构特征基线 72.7%、高置信档 95.8%、逐条待核（跨 ISA 6.5% 是负结论）；旧口径 84.2% 含泄漏**已作废**；不给名字（2026-11，接 §37 / §39 / §40）

> **§35 口径块（唯一权威，2026-11-09 `docs/160` 复核后写定）：本节准确率只引「同 ISA · 留出半 · 预注册选中 76.4%」这一个数；78.2% 只能作「23 组并列桶的最高值」引用；84.2% 已作废。`docs/00` §0.1b 与 `docs/HANDOVER.md` §0.0.0.2c 的对应行逐字指向本块。**
>
> | 口径 | 留出半 top-1 / top-5 | 怎么用 |
> |---|---|---|
> | **预注册配置 `scal=0.25`**（选择规则先定后用，§43.4） | **76.4% / 89.1%** | ← **引用这个** |
> | **并列桶最高**（`scal=0.5` 等 **23 组**在调参半打平 82.5%） | 78.2% / 89.1% | 只能说"23 组并列桶的最高值"，**不许当 headline** |
> | 95% CI（n=165，bootstrap B=2000，§44.4） | **[72.12%, 84.24%]** | ±6 点 ⇒ **1~2 点的差不可判定** |
> | 基线（51 号**纯结构特征**，本节主体 §35.3.1） | 72.7% / 88.5% | `+5.5` 点 = 78.2 − 72.7；预注册是 `+3.7` 点 |
> | 历史口径（含泄漏特征 `strs` = `Location` 文件名） | ~~84.2% / 93.3%~~ | **已作废**，见 `docs/159` §3.2 |
> 口径注：63 号（§44.3④）用**另一条**预注册规则在它自己的 318 组网格上选中 **77.0%**，与 76.4 只差 **1 个样本**（n=165 上 1 个样本 = 0.6 点）⇒ 76.4 / 77.0 / 78.2 **同在一个噪声带内**，它们之间的差**不构成"涨了"**；引用值仍是 **76.4%**。

> **工具**：`tools/callgraph_fingerprint.py`（`build` / `verify` / `tune2` / `calib` / `run` / `merge` / `report` / `probe`，
> 以及去泄漏重训新增的 `ablate` / `tune3` / `runall` —— 都带 `--jobs N` 进程池）；
> **夹具**：`fixtures/callgraph_fingerprint.tsv`（12,736 行 × 16 列，本节 §41.5 的表由它生成）。
>
> **两代的配置与权重**（数字口径见上面的「§35 口径块」，引用时必须连它一起引）：
> * **旧代（含泄漏，2026-11-08）**：留出半 top-1 **84.2%** / top-5 93.3%；权重 `size1 hist.5 gram2 consts.5 caller.3 strs.2`。
>   这个数**被 `Location` 文件名撑高**（`docs/159` §3.2），**已作废，不许再引用**。
> * **本代（去泄漏重训，2026-11-09）· 纯结构特征**：留出半 top-1 **72.7%** / top-5 **88.5%**（调参半 81.9% / 91.6%）；
>   权重 `size.25 gram2 consts.25 caller.5`，`strs`/`strs_s`/`hist` **全为 0**。见 **§35.3.1**。
>   再叠加 §43 的 `scal`（常量 xref）才是 **76.4% / 78.2%**，即上面口径块的头两行。

### 35.0 一句话结论 + 四问四答

**13,263 个函数里，527 个引用了 `src/*.rs` 的 `panic::Location`（§37/§39/§40 已处理），
剩下 12,736 个一个 `src/` `Location` 都不引用 —— 三份符号表里都没有它们，名字要不回来了。**
（**审计 159 发现原值「都没有」不精确，实测 6 个有名字**：工具自己的 `report` 打印「目标集合里有一个名字的 6 个」= `named_linux()` 354 − ∩527 348。）
本节给这 12,736 个做**结构身份指纹**：四份构建全量建库，再用**不含名字、不含地址、不含 `Location`**
的打分器跨构建配对，最后用 348 个已定名函数做**分半正对照**量出准确率。

| 问题 | 结论 | 档位 |
|---|---|---|
| **(a) 指纹库** | 四份构建**全量**建成：Linux 13,263 / Android 12,609 / Windows 51,985 / WinEarly2026 43,096（每份都有 `size`/指令直方图/常量/被调者/调用者/引用字符串/机器码 hash） | **观测** |
| **(b) 正对照（**去泄漏**）** | 同 ISA（Linux↔Windows 2.0.60）留出半 **top-1 72.7% / top-5 88.5%**；调参半 81.9% / 91.6%。高置信档（`score≥0.65 & margin≥0.05`）留出半 **95.8%**（n=72）、调参半 100%（n=74）。⚠ 全部只是**「已定名 348」**这一批上的数。旧代 84.2%/93.3% **含泄漏、已作废** | **观测**（只对 348） |
| **(c) 12,736 的结果** | **高置信同源 2,399 / 推断同源 1,092 / 歧义 2,689 / 未知 6,556**（去泄漏重训后重出，见 §35.5.2；旧代含泄漏是 2,745 / 528 / 5,591 / 3,872）。高置信那 2,399 里 **514 个 <256 B，精度未校准** | **推断**（不是名字） |
| **(d) 跨 ISA（Android）** | 同一套打法 top-1 只有 **6.5%**（留出半）⇒ **跨 ISA 不可匹配，本节把它当负结论报，不当证据用** | **未知** |

> **口径之二 · 数字怎么读（`docs/159` 审计 + **去泄漏重训** 之后写定；引用本节要连本节开头的「§35 口径块」**与**这段一起引）：**
>
> **结论 = 「结构同源候选」：全体 top-1 **72.7%**（留出半，纯结构特征），高置信档 **95.8%**（n=72/165），逐条待核。**
> （**该引用的是 76.4%** —— 72.7 是基线，加 §43 的 `scal` 才是 76.4；见本节开头的口径块。）
>
> ```
> 84.2% 是泄漏撑出来的：strs 特征就是 panic::Location 的 file（正对照 348/348 带 src/*.rs，目标集合 0/12,736 带）。
> 关掉它 → 73.3%（只关 strs）/ 72.7%（重训默认）；把泄漏加回来 → 85.5%。302 组结构权重网格没有一组超过 73.3%。
> ```
>
> 四件事一起看才不误读：
>
> 1. **全体准确率与档位精度是两个数，不许互相替身。** 全体留出半 top-1 只有 **72.7%**；
>    「高置信档精度 95.8%」是**该档位里 top-1 对的比例**，只覆盖 72/165 = 43.6% 的真值行
>    （`calib` 的 R4）。把 95.8% 说成"整体准确率"、或把 72.7% 说成"档位精度"，都是错的口径。
> 2. **`strs`(F7) 是泄漏，已关掉（权重 0）。** 它就是 `panic::Location` 的 `file` 字段
>    （`panic::Location` 前 16 B 是 `(&'static str, len)`，被扫描器当成 (ptr,len) 槽解成文件名）：
>    正对照 **348/348 = 100%** 带自己的 `src/*.rs` 串，目标集合 **0/12,736** 带。
>    关掉后同一总体掉 **10.9 点**（84.2 → 73.3），把 `consts` 一起关再掉到 71.5（§35.3.1 的表）。
> 3. **去掉 Location 之后的字符串特征（`strs_s`）实测也不出力**：剔掉一切 Rust 源文件路径后
>    覆盖率两侧重新对齐（正对照 94/348 = 27.0% vs 目标 2,201/12,736 = 17.3%），但权重加 0.2
>    两半 top-1 **一格不动**（0/331 翻转）⇒ 默认同样为 0。
> 4. **`hist`(F2) 在最终配置里权重 0**：命中数两半一格不动（逐地址看，调参半 0/166、留出半 1/165
>    个 top-1 预测变了，`docs/159` §3.2 首次实测、本代复核），留着权重只会让人误以为它有贡献。
>
> ⇒ 独立证据（都不看分数）：**抽检 20/20「像」**、**反向检验 10 个里 7 个地址+名字都对**
> （6 个高置信行里 5 个对，错的正是同模块近孪生）。见 `docs/159` §3/§4/§7/§9。

**这不是命名。** 本节产出的是「这个 Linux 函数与 Windows 的哪个函数**结构同源**」+ 结构角色，
名字仍然没有 —— 而且 §35.5.2 的 2,399 个高置信里 **0 个是逐字节相同的机器码**（`bsig` 全不同），
所以连它们也只是**推断**级，不是「逐位验证」。

### 35.1 指纹库：四份构建、每份都是全量

口径与既有夹具一致（不是这里另起的）：Linux 用 Ghidra 起点表 `funcstarts_ghidra_va.pkl`
（与 `fixtures/name_to_addr.tsv` 同口径）、Android 用 `.symtab` 的 FUNC、Windows 用 `.pdata` 的
`RUNTIME_FUNCTION` + 未被覆盖的 COFF FUNC 符号（= `three_way_match` 的 `elf_universe` / `pe_universe`）。

| 构建 | 函数数 | 有指纹 | 有被调者 | 有调用者 | 引用字符串 | ICF 等体组 | `Location` 结构 |
|---|---|---|---|---|---|---|---|
| Linux `2026-08-28`（目标） | **13,263** | 13,263（100%） | 7,228 | 5,836 | 3,568 | 119 组 / 548 地址 | 5,300 |
| Android `2.0.60` | **12,609** | 12,609（100%） | 9,443 | 8,307 | 3,017 | 105 组 / 456 地址 | 5,223 |
| Windows `2.0.60` | **51,985** | 51,985（100%） | 47,216 | 15,170 | 11,565 | 128 组 / 452 地址 | 6,284 |
| Windows `early2026` | **43,096** | 43,096（100%） | 37,427 | 14,393 | 15,595 | 175 组 / 723 地址 | 6,037 |

**两处踩过的坑，写在这里免得后人复发**（都是"扫描器自己停了"而不是"没有函数"）：

1. **capstone 的 `disasm` 遇解码失败会停，不会跳。** 第一版直接扫 Android 的 `.text`（5,223,648 B）
   只出 **673,319** 条指令（51.6% 的字节），后半个 `.text` 的 6,686 个函数**全是零指令**。
   改成「跳洞」（arm64 跳 4 字节、x86 跳 1 字节）后是 **1,305,676** 条指令、12,609 个函数 100% 有指纹。
   洞的个数：Android 15 处、两份 DLL 各 20 处、Linux 0 处。
2. **`&'static str` 常走 (ptr,len) 槽。** 只认"直接指向字符串字节"时全 Linux 只有 2,073 个函数有字符串
   （`lea rdi,[rip+.rodata]` 那种）；把 `.data.rel.ro` 里 8+8 字节的 (ptr,len) 也解出来之后是 **3,568 个**
   （§20.2 的同一条口径）。不解析它会把"字符串特征"整列做成噪声。

### 35.2 判据：指纹算什么，为什么是这几个字段

| 代号 | 字段 | 为什么这么设计 |
|---|---|---|
| **F1** | `size`（字节） | 跨构建最稳的量（真配对 size 比 p05/p95 = **0.86 / 1.07**，见 §41.3），只当**闸门**不当证据 |
| **F2** | `hist`（助记符直方图）+ `hist_hash` | `hist_hash` 是**与 `PYTHONHASHSEED` 无关**的稳定 hash（§39.7 的教训）。⚠ 本代**权重 0**：清零后两半 top-1 一格不动（§35.3.1），「唯一出力的两项之一」那句在最终配置下不成立 |
| **F3** | `gram`（助记符**三元组**集合） | 顺序敏感、抗位移差异：`call rel32` 的位移变了但助记符序列不变。**本节最出力的特征**（§41.3） |
| **F4** | `consts`（≥0x100 的立即数，**不含**地址） | 只收「不落在任何节里」的立即数；函数地址**绝不**进常量集（跨构建无意义）。本代保 **0.25**：关掉它两半各掉 1.8 / 1.2 点（§35.3.1）；审计 §3.2 只证实 3/348 的 Location 行号落进来 ⇒ **不是系统性泄漏** |
| **F5** | `callee_sizes` / `callee_bsig`（被调者**多重集**，ICF 归一） | 被调者身份不能存地址（跨构建/跨 ISA 不同），所以存 ① 尺寸多重集（跨 ISA）② 机器码 hash 多重集（同 ISA，**ICF 合并后同一份代码只算一次**） |
| **F6** | `callers` / `caller_sizes` / `caller_bsig`（调用者多重集） | 同上；调用者是"结构角色"最直接的东西 |
| **F7** | ~~`strs`~~ → **`strs_s`**（引用到的字符串内容 sha1 前 8 位，**扣掉一切 Rust 源文件路径**） | 内容 hash 而不是偏移，所以跨构建可比。原始 `strs` **是泄漏**（= `panic::Location` 的 `file`）⇒ 本代权重 **0**，只在 `ablate` 里复现消融；扣掉 `.rs` 路径后的 `strs_s` 覆盖率两侧对齐（27.0% vs 17.3%），但**实测不出力**，权重同样 0 |
| **F8** | `bsig`（自身机器码 sha1 前 12 位） | ICF 判据：**同一份机器码**才算归并；"形状相同"不算（§41.6 第 3 条） |
| **F9** | `cls`（14 类归一（含 `other`）：move/load/store/arith/bit/cmp/sel/jump/call/ret/stack/fpu/pad） | 唯一为**跨 ISA**准备的字段（arm64 的 `ldr` ↔ x86 的 `mov r,[m]`）；评分时必须**不看**偏移/立即数 |

**打分器只用上表**，不读名字、不读地址、不读 `Location` 键；**候选池 = 另一份构建的整个函数宇宙**
（Windows 51,985 个，不是"有名函数池"——12,736 个的对应体大多本身也没名字，池子只放有名的就是作弊）。

> **审计 159 发现原值「不含 Location」在特征层面不成立 —— 已整改（本代 `strs` 权重 0）**：
> `panic::Location` 结构体前 16 B 是 `(&'static str, len)`，被扫描器当「(ptr,len) 槽」解成文件名字符串 ⇒
> 正对照 **348/348（100%）** 的函数 `strs` 里都含自己的 `src/*.rs`，而 12,736 目标集合 **0/12,736** 带。
> 权重清零重跑（同真值同分半）：留出半 top-1 **84.2% → 73.3%**（`strs`+`consts` 都清零 71.5%）；
> `hist`(F2) 可清零而两半一个 top-1 都不变（0/331 翻转）。见 `docs/159` §3.2 与 **§35.3.1**（重训全过程、
> 302 组权重网格、天花板证据）。

### 35.3 正对照（硬门槛）：同 ISA 留出半 **72.7% / 88.5%**（去泄漏；旧代 84.2% 含泄漏已作废），跨 ISA **6.5%**

**真值怎么来的（这一节比准确率重要）：**

1. 测试集 = §40.1 的 **348**（三份夹具的名字并集 ∩ 527）。本工具复算：
   `named_linux()` = **354** 个地址，∩527 后 = **348**（差的那 6 个正是 §40.1 列出的"有名字但不在 527 内"）。
2. Linux↔Windows 的真值 = `fixtures/name_to_addr_v2.tsv` evidence 的 `win_addr=`（**只读不重算**，301 个 1:1 对）
   **∪** 本工具的严格 `Location` join（333 个）。两者重叠的 **295 个地址 100% 一致、冲突 0 个**。
   ⇒ 并集 **331 个**进测试集。
3. **第一版真值是错的，必须记下来**：当时用"把函数引用的 `Location` 键集合的**并**去对侧查"
   这种松 join，它把 Linux `0x3a2e10`（**9,936 B / 1,848 条指令**）对到 Windows 一个 **1,019 B**
   的函数上（**体量比 0.10** —— 肉眼就知道错了）。松 join 会被"很多函数共享的 `Location`"带偏。
   改成 **每个键两侧各唯一 + 正反向都必须指向同一个函数** 之后，真配对 size 比收紧到
   p05/p95 = **0.86 / 1.07**（松 join 那版里 9.75 这种比值也有），准确率随之从
   **16.7% 跳到 89.8%** —— **16.7% 那个数一度被我当成"跨构建不可匹配"，其实是真值坏**。
   这条是本节最该记住的教训：**正对照的真值错了，后面所有结论都是错的**。
4. 分半：按 **Linux 地址** `sha1` 奇偶（地址不在特征里，所以与"难不难"无关；不用名字分半是因为
   名字键有两套 `parse_name`，§40.3 的教训）。调参半 166 / 留出半 165。

| 目标 → 候选池 | 半 | n | **top-1** | **top-5** | 候选数中位（闸门 [0.7,1.4]） | 随机基线 |
|---|---|---|---|---|---|---|
| Linux → **Windows 2.0.60**（同 ISA，**旧代·含泄漏·作废**） | 调参半 | 166 | ~~89.8%~~ | ~~95.8%~~ | 6,806 | 0.015% |
| Linux → **Windows 2.0.60**（同 ISA，**旧代·含泄漏·作废**） | **留出半** | 165 | ~~84.2%~~ | ~~93.3%~~ | 6,310 | 0.016% |
| **同 ISA · 本代（去泄漏重训）** | 调参半 | 166 | **81.9%** | **91.6%** | 6,806 | 0.015% |
| **同 ISA · 本代（去泄漏重训）** | **留出半** | 165 | **72.7%** | **88.5%** | 6,310 | 0.016% |
| Linux → Android 2.0.60（跨 ISA） | 调参半 | 167 | 10.2% | 21.0% | 1,862 | 0.054% |
| Linux → Android 2.0.60（跨 ISA） | **留出半** | 169 | **6.5%** | 17.2% | 1,519 | 0.066% |
| Linux → Windows early2026（同 ISA，**不同版本**） | 留出半 | 119 | 52.9% | 66.4% | 6,477 | 0.015% |

**候选窗口的召回代价**（调参半，真配对落在 `size` 比窗口内的比例）：

| 窗口 | 保住真配对（同 ISA） | 候选数中位 | 保住真配对（跨 ISA） |
|---|---|---|---|
| [0.33, 3.00] | 165/166 = 99.4% | 25,147 | 166/167 = 99.4% |
| [0.50, 2.00] | 164/166 = 98.8% | 16,717 | 165/167 = 98.8% |
| **[0.70, 1.40]**（本节用） | **161/166 = 97.0%** | **6,806** | 161/167 = 96.4% |
| [0.80, 1.25] | 159/166 = 95.8% | 3,372 | 140/167 = 83.8% |

**特征消融（只在调参半，窗口 [0.70,1.40]；**旧代·含泄漏**，本代的见 §35.3.1 ②）—— 这张表决定了旧代权重：**

| 配置 | top-1 | | 配置 | top-1 |
|---|---|---|---|---|
| size + hist | 23.5% | | size + hist + **cbsig**（被调者机器码多重集） | 23.5% |
| size + **gram** | **74.7%** | | size + hist + **rbsig**（调用者机器码多重集） | 23.5% |
| size + hist + gram | 75.3% | | 全特征（9 项） | 85.5% |
| size + hist + consts | 23.5% | | 全特征 + 计数项 | 77.7% |
| size + hist + **callee**（被调者尺寸多重集） | **3.0%** | | **gram 主导（最终采用）** | **89.8%** |
| size + hist + **caller**（调用者尺寸多重集） | **41.0%** | | gram + 邻域 | 78.3% |
| size + hist + strs | **9.6%**（见下） | | 去掉 callee 的全特征 | 81.3% |

**`strs` 单独加成反而把 top-1 从 23.5% 拉到 9.6%（旧代·含泄漏下的测量，仍成立：字符串集合本身跨构建漂移大）**：真配对引用的字符串集合
Jaccard **中位只有 0.500**（166/166 对两侧都有字符串，不存在"一侧空"的稀释问题）——
跨构建的字符串引用本身漂移很大（`.rodata` 布局不同、`format!` 展开不同、`&str` 前缀相同但拼接不同），
于是"字符串恰好一致"的诱饵被抬到了真身前面。所以它在最终权重里只留 0.2（配合 `gram` 时不伤害精度）。

最终权重（`W_SAME`，**旧代·含泄漏·已作废**）：`size 1.0 / hist 0.5 / gram 2.0 / consts 0.5 / caller 0.3 / strs 0.2`，
被调者、调用者机器码多重集、计数项的权重**都是 0**（理由见 §41.6）。
本代权重见 **§35.3.1**（`size 0.25 / gram 2.0 / consts 0.25 / caller 0.5`，其余全 0）。

### 35.3.1 去泄漏重训：关掉什么、重训出什么、天花板在哪（2026-11-09，`agent/fingerprint-v2`）

**为什么必须重训**：审计 `docs/159` §3.2 查明旧代的 84.2% 被 `strs`(F7) 撑高 ——
`panic::Location` 的前 16 B 是 `(&'static str, len)`，扫描器把它当 (ptr,len) 槽解成了**文件名**，
于是"看得见文件名"的正对照与"看不见"的目标集合被当成了同一个总体。旧代只**打折**（报 73.3%），
本代把特征**真的关掉**、在无泄漏设置下重新调参、并把两半都量一遍。

**① 关掉哪些特征、为什么**

| 特征 | 处置 | 依据（本代实测，两半都在 §35.3.1 ② 的表里） |
|---|---|---|
| **`strs`（原始字符串集）** | **权重 0（关掉）** | 它就是 `Location` 的 `file`：正对照 **348/348** 带自己的 `src/*.rs` 串，目标集合 **0/12,736** 带（100% vs 0% ⇒ 不是结构）。关掉它留出半 **−10.9 点**（84.2→73.3）；把它加回来 **+12.8 点**（72.7→85.5）⇒ 这 11~13 点全是捷径 |
| **`strs_s`（扣掉一切 Rust 源文件路径的字符串）** | **权重 0** | 剔除 `src/*.rs` 与 `/rustc/<hash>/library/…*.rs`、`.cargo/…*.rs` 之后覆盖率重新对齐（正对照 **94/348 = 27.0%** vs 目标 **2,201/12,736 = 17.3%**），但加权重 0.2 后两半 top-1 **逐地址 0/331 翻转**（0/166 + 0/165）⇒ 字符串这一族**去泄漏后没有信息** |
| **`hist`(F2)** | **权重 0** | 命中数两半一格不动（逐地址翻转 0/166、1/165 —— 变的那一个仍是命中，所以计数不变）；旧代 `docs/159` §3.2 首次实测，本代复核。`gram` 的三元组集合已经把它的信息吃完 |
| **`consts`(F4)** | **降权到 0.25**（不关） | 关掉两半 **−1.8 / −1.2 点**（它是真出力）；整体覆盖率 41.7% vs 20.2% 看着像不对称，但**按体量分桶后两侧贴齐**（见下表）⇒ 那是"正对照更大"的体量混淆，**不是泄漏**。审计 §3.2 也只证实 3/348 的 Location 行号落进 `consts` |
| `callee` / `cbsig` / `rbsig` / `ncal` / `ncall` / `cls` | **权重 0** | 网格第二阶段专门扫过（`callee/counts/bsig/cls/strs_s` 各两档 = 32 组）：加进去最好也只有 81.9%（不优于不加），两半无增益 |

`consts` 的体量混淆（这就是"降权而不关"的理由，也是它唯一的辩护）：

| 体量桶 | 正对照 348 里带 `consts` | 12,736 里带 `consts` |
|---|---|---|
| 64–256 B | 1/32 = 3.1% | 439/4,546 = 9.7% |
| 256–1,024 B | 52/191 = 27.2% | 1,291/4,110 = 31.4% |
| 1,024–4,096 B | 59/92 = 64.1% | 581/1,006 = 57.8% |
| ≥4,096 B | 33/33 = 100% | 107/126 = 84.9% |

**② 消融表：清零前后（同一真值、同一分半、同一候选窗口；两半都报）**
（① 旧代发布值及其派生行 ⑫⑬⑭⑮ 是**含泄漏·已作废**的口径，保留只为对照；本代引用口径见本节开头的「§35 口径块」）

`$PY tools/callgraph_fingerprint.py ablate --jobs 15 --coverage`（15 组，**墙钟 47.7 s**、CPU 701 s）

| 配置 | 调参半 top-1 / top-5 | **留出半 top-1 / top-5** |
|---|---|---|
| ① 旧代发布值（**含泄漏** `strs` 0.2） | 89.8% / 95.8% | **84.2% / 93.3%** ← 作废 |
| ② **本代默认（无泄漏）** | 81.9% / 91.6% | **72.7% / 88.5%** |
| ③ ② − `consts` | 80.1% / 91.6% | 71.5% / 88.5% |
| ④ ② − `caller` | 81.3% / 91.0% | 70.9% / 88.5% |
| ⑤ ② − `size` | 80.7% / 90.4% | 73.3% / 88.5%（+0.6 = 1 个样本，噪声） |
| ⑥ ② − `gram` | 36.1% / 49.4% | **33.3% / 49.7%** ← `gram` 是主力 |
| ⑦ ② + `strs_s`（干净字符串） | 81.9% / 91.6% | 72.7% / 88.5%（**一格不动**） |
| ⑧ ② + `cls`（14 类直方图） | 81.9% / 91.6% | 73.3% / 88.5%（+1 样本） |
| ⑨ ② + `callee`+`counts`+`bsig` | 79.5% / 91.6% | 72.1% / 88.5%（更差） |
| ⑩ ② + `strs`（**把泄漏加回来**） | 90.4% / 96.4% | **85.5% / 94.5%** |
| ⑪ ① − `strs`（审计 §3.2 那条） | 81.3% / 91.0% | **73.3% / 87.3%** |
| ⑫ ① − `consts` | 88.0% / 93.4% | 82.4% / 93.3% |
| ⑬ ① − `hist` | 89.8% / 95.8% | 84.2% / 93.3%（**一格不动**） |
| ⑭ ① − `strs` − `consts` | 79.5% / 88.6% | 71.5% / 87.3% |
| ⑮ ① `strs=2.0`（放大泄漏） | 86.7% / 94.6% | 83.6% / 93.3% |

三条可以直接引用的事实：
1. **`strs` 的"贡献"是 11~13 点**：⑪（只关 strs）73.3% vs ① 84.2%，⑩（加回来）85.5% vs ② 72.7%。
2. **`hist` 贡献 0**（⑬ 与 ① 逐格相同），**`strs_s` 贡献 0**（⑦ 与 ② 逐格相同：逐地址 top-1 预测
   0/166、0/165 个变化），`cls`/`callee`/`counts`/`bsig` 全是噪声级（`cls` 逐地址翻转 0/166、1/165）。
   反过来，**`strs` 一加进来就改了 14/166 + 22/165 个预测**（不是只抬分数）。
3. **调参半系统性更容易**：连含泄漏的旧代也是 89.8 vs 84.2；去掉泄漏后差距拉大到 81.9 vs 72.7
   ⇒ **单看一半会高估 9 点**，所以本节两半都报。

**③ 无泄漏权重网格（只在调参半上选，留出半不参与）**

| 阶段 | 轴 | 组数 | 墙钟（jobs） | 调参半最高 | 选中 |
|---|---|---|---|---|---|
| 1 粗网格 | `size`×`gram`×`hist`×`consts`×`caller` | 162 | **649.4 s（12）** | 82.5% | 见下 |
| 2 加次要特征 | `cls`×`callee`×`counts`×`bsig`×`strs_s` | 32 | ~124 s（12） | 82.5%（**没涨**） | 全部不加 |
| 3 细化 | `size`×`gram`×`consts`×`caller` 邻域 | 108 | ~211 s（12） | 82.5% | — |

**选择规则先定后用**（写在 `tune3` 里，不是看完留出半再挑）：在"与最高分只差 1 个样本（1/166 = 0.6%）"
的并列桶里，取**非 0 特征最少**的配置，再按 top-5、标签排序。
选中 **`size 0.25 / gram 2.0 / consts 0.25 / caller 0.5`**（调参半 81.9%，并列桶 31 组）。

**④ 本代最终实测（`verify`，同 ISA linux→win，候选池 51,985）**

| 半 | n | **top-1** | **top-5** | 高置信档（`score≥0.65 & margin≥0.05`）精度 |
|---|---|---|---|---|
| 调参半 | 166 | **81.9%** | 91.6% | 100%（n=74） |
| **留出半** | 165 | **72.7%** | **88.5%** | **95.8%**（n=72） |

**⑤ 天花板：结构指纹在这批数据上就到这儿**（这是结论，不是失败）

1. **302 组结构权重网格（阶段 1+2+3）在调参半上最高 82.5%，拿到留出半全部落在 72.7~73.3%**
   （`tune3 --holdout 8` 把并列桶前 8 组各报一次：72.7/72.7/73.3/73.3/72.7/72.7/72.7/72.7）。
   ⇒ **调参半上多出来的 9 点不转移到留出半**，那是网格对 166 个样本的过拟合。
2. **把 13 个结构特征（size/hist/gram/consts/callee/caller/strs_s/ncal/ncall/cbsig/rbsig/cls）里
   任何组合加进来都没有超过 73.3%**：加 `strs_s`/`cls` 一格不动，加 `callee/counts/bsig` 更差，
   关 `consts`/`caller` 更差，关 `gram` 崩到 33.3% ⇒ **可用的结构信息已经被 `gram` 吃干**（**§43 之后要补一句**：结构信息确实被 `gram` 吃干了，
但**非结构**的常量 xref 还有 +5.5 点（**预注册选中那组是 +3.7 点**）—— 留出半 **76.4%（预注册）/ 78.2%（并列桶最高）**，仍未过 80%）。
   **2026-11 复核（`docs/160`）**：72.73 / 88.48 与 78.18 / 89.09 **逐位复现**（120/165、146/165、129/165、147/165），
   「不是 `Location` 行号通道」也**成立**（逐样本 9 条转对里 0 条靠行号；全构建行号整段扣掉仍 76.97%，泄漏上界 ≈1.2 点）。
   ⚠ 但本句该写成「**留出半 76.4%（预注册选中）/ 78.2%（23 组并列桶最高）**」（= 本节开头的「§35 口径块」）：78.2 是并列桶里的**最大值**，
   工具自己的选择规则给 76.4（§43.4）。泄漏上界也补上了：精确去噪（`scal_c`）只掉 **1** 个样本、
   逐样本 9 条转对里 **0** 条靠行号 ⇒ 非泄漏**成立**。另根因句要补：`consts` 有**下界 `0x100` 与上界 `2^32` 两条**边界，
   单独任一条都拿到绝大部分增益（`2..0xFF` +6 / `>2^32` +7 / 本来就在 `consts` 里的 `0x100..2^32` **+0**）。详见 **`docs/160`**。
3. **唯一能把数拉回 84% 的东西就是泄漏本身**（⑩ 85.5%）⇒ 旧代的 84.2% 不是"结构指纹的能力"。
4. **目标集合比正对照更难**：留出半按体量分桶 64–256 B **62.5%**（n=16）、256–1,024 B **69.0%**、
   1,024–4,096 B **76.0%**、≥4,096 B 100%；而 12,736 里 **58.8% 在 <256 B**（§35.7 第 2 条）。
   ⇒ 12,736 上的**期望准确率低于 72.7%**（量级 65%），本节不给点估计。

**⑥ 并行（本次重训的算力口径）**：全部用进程池（`--jobs N`，fork 后共享已载入的指纹库，
**不改任何数字**：`--jobs 1` 与 `--jobs N` 的输出逐位相同，实测 8 组配置串行 154.7 s / `--jobs 8` 23.0 s
= **6.7×**）。本轮实测加速比：

| 任务 | 项数 | jobs | 池墙钟 | CPU（user+sys） | 加速比 |
|---|---|---|---|---|---|
| 网格阶段 1 | 162 | 12 | 649.4 s | 6,547 s | **10.1×** |
| 消融表 | 15 | 15 | 47.7 s | 701 s | **14.7×** |
| 全量 8 片 + merge | 8 | 8 | 191.7 s | 1,504 s | **7.8×** |
| 受控对照（同 8 组配置） | 8 | 1 → 8 | 154.7 s → 23.0 s | 180.7 s | **6.7×** |

### 35.4 档位门槛：调参半定、留出半报数

分数门槛（同 ISA，调参半 → 留出半的 top-1 精度；**下表是旧代·含泄漏**，本代的表在后面）：

| 门槛 | 调参半 | 留出半 | | 门槛 | 调参半 | 留出半 |
|---|---|---|---|---|---|---|
| ≥0.40 | 89.8% (166) | 84.8% (164) | | ≥0.70 | 94.4% (125) | 90.0% (120) |
| ≥0.50 | 90.3% (165) | 85.7% (161) | | ≥0.75 | 93.6% (94) | 90.4% (94) |
| ≥0.55 | 90.7% (161) | 86.2% (159) | | ≥0.80 | 96.2% (53) | 95.8% (48) |
| ≥0.60 | 91.8% (158) | 86.1% (158) | | ≥0.85 | 100% (17) | 88.2% (17) |
| ≥0.65 | 94.5% (146) | 89.1% (147) | | ≥0.90 | 100% (4) | 75.0% (4) |

**真正起作用的是 `margin`（top-1 与 top-2 的分差），不是分数本身** —— 这是本节最实用的一条
（下表同样是**旧代·含泄漏**）：

| 规则 | 调参半 | 留出半 |
|---|---|---|
| R1 `score≥0.80` 且 `margin≥0.05` | 100% (36) | 97.1% (34) |
| R3 `score≥0.80` 且 `size≥256` | 100% (51) | 95.7% (46) |
| **R4 `score≥0.65` 且 `margin≥0.05`**（**高置信同源**） | **100% (106)** | **98.0% (98)** |
| R7 `score≥0.50` 且 `margin≥0.05`（**推断同源**） | 98.3% (118) | 96.2% (106) |
| R8 `score≥0.50`（不看 margin） | 90.3% (165) | 85.7% (161) |

R4 与 R7 之差那 8 行（留出半）的精度约 **74%**，所以两档分开写。

> **本代（去泄漏）重算：分数门槛单独已经选不出精度。** `calib` 的规则「调参半精度≥95% 且 n≥40」
> 在新权重下**没有任何门槛满足**（≥0.80 时调参半 100% 但 n=25 < 40；≥0.75 是 83.7%），
> 工具按设计回退到 `score≥0.00` —— 也就是说**分数本身不再带精度信息**，把精度顶上去的还是 `margin`：
>
> | 本代规则 | 调参半 | **留出半** |
> |---|---|---|
> | R4 `score≥0.65` 且 `margin≥0.05`（**高置信同源**） | **100% (74)** | **95.8% (72)** |
> | R7 `score≥0.50` 且 `margin≥0.05`（**推断同源**含上一档） | **100% (110)** | 96.1% (102) |
> | R4 与 R7 之差那 30 行（留出半） | — | ≈96.7%（两档精度差别在噪声内） |
> | R8 `score≥0.50`（不看 margin） | 83.1% (154) | 74.2% (155) |
>
> ⇒ 本代**高置信与推断两档的精度几乎相同**（95.8% vs ≈96.7%），档位区分度全部来自 `margin`。
> **档位门槛本轮不动**（0.65 / 0.50 / 0.05）：R4 与 R7 在调参半上同为 100%、R7 覆盖更大，
> 按"精度相同取覆盖"本可以把高置信门槛降到 0.50，但那会让新夹具与旧夹具不可比
> —— 这一条**登记为下一轮的口径变更项**，本轮只报数、不改门槛。

**单射闸门**
（一个 Windows 函数被多个目标认领就降档）在正对照两半里**各去掉 0 行**，精度不变 ——
但这只是因为正对照的真值本来就是 1:1（调参半 106→106、留出半 98→98），
**不是因为它被验证过**（下一条就是它没生效时的后果）。
最终档位（`tools/callgraph_fingerprint.py::tier_from_score` + `apply_gates`）：

> **审计 159 §6 的硬错误（2026-11-08 已修）：单射闸门原来只在「分片内」生效。**
> `cmd_run()` 的 `claim` 计数只数**本分片**的行，而 `run` 用 `targets[i::8]` **按地址跨步**切分 ⇒
> 结构孪生通常地址相邻，几乎必然落在不同片，闸门永远看不见它们。实测后果：
> **2,803 行只落在 2,772 个 Windows 目标上，25 个目标被 ≥2 行认领（涉及 56 行）**，
> 而且这 56 行都没有 `multi-claim` 注记；见证 Windows `0x1800ead70` 被 **5** 个 Linux 函数认领，
> 工具降了同片的 2 个、漏了跨片的 `0x6baef0`（仍是高置信）⇒ 56 行里至少 **31 行必错**。
> **修法**：把判档 + 单射挪到 `merge`，对**全部 12,736 行**重算一次（`apply_gates()`，`run`/`merge`
> 共用同一个函数）；目标被 ≥2 行认领时这些行**全部**降到「推断同源」+ `note=multi-claim`，
> **不采用"只留分数最高的一个"** —— 近孪生（§35.7 第 6 条的 `update_names_button_texture`）的
> 分数差落在噪声内，"取最高分"等于在一组没有信息的候选里挑一个冒充高置信。
> 重出的结果与逐档对比见 §35.5.1；`calib` 另加了合成**负对照**，证明闸门真会开火
> （`docs/159` §6 建议的那一条）。

| 档位 | 判据 | 实测精度（留出半） |
|---|---|---|
| **高置信同源** | `score≥0.65` 且 `margin≥0.05` 且**全局**单射（`merge` 重算） | **本代 95.8%**（n=72/165；旧代含泄漏 98.0%，n=98）—— ⚠ **只对「已定名 348」这一批成立**，且**只覆盖 43.6% 的真值行**；对 12,736 只能说「结构同源候选、逐条待核」（§35.0 口径块、§35.7） |
| **推断同源** | `score≥0.50` 且 `margin≥0.05`（不含上一档） | 本代 ≈96.7%（n=30/165，与高置信档差别在噪声内）；旧代 ≈74% |
| **歧义** | `score≥0.50` 但 `margin<0.05`（打平/贴太近） | 不当身份用 |
| **未知** | `score<0.50` 或窗口里没有候选 | — |

### 35.5 结果：12,736 个里做了 12,736 个（**下表是旧代·含泄漏**，本代见 §35.5.2）

**全量做完了，没有分批截断**（8 片并行，每片 1,592 个，合计 12,736）。
下表是**单射修好之后重出的夹具**（§35.5.1 给了与修前的逐档对比）：

| 档位 | 个数 | 占 12,736 | 其中 `size<256 B`（**精度未校准**，见 §41.7） |
|---|---|---|---|
| **高置信同源** | **2,745** | 21.6% | 610 |
| 推断同源 | 528 | 4.1% | — |
| 歧义（打平） | 5,591 | 43.9% | — |
| **未知** | **3,872** | 30.4% | — |

⇒ **能给出「高置信同源」的 2,745 个（21.6%）；只能写「未知」的 3,872 个（30.4%）**；
剩下 6,119 个（推断 528 + 歧义 5,591）是"有候选但不够格"的中间态，**不当身份用**。

### 35.5.1 单射修好之后：2,803 → 2,745，必错的那批去哪了（**旧代·含泄漏**；本代见 §35.5.2）

`docs/159` §6 的硬错误修完（判档 + 单射挪到 `merge` 全局重算，规则见 §35.4），
`run` 的 8 个分片原样重跑、`merge` 重出 `fixtures/callgraph_fingerprint.tsv`。
**数字变小是正常的**：修掉的是"同一件事被算成两个高置信好结果"。

| 项 | 修前（片内闸门） | 修后（全局闸门） |
|---|---|---|
| 高置信同源 | 2,803 | **2,745**（−58，−2.1%） |
| 推断同源 | 468 | **528**（+60） |
| 歧义 | 5,592 | 5,591（−1） |
| 未知 | 3,873 | 3,872（−1） |
| 合计 | 12,736 | 12,736 |
| 高置信覆盖的不同 Windows 目标 | 2,772（**2,803 行挤在 2,772 个目标上**） | **2,745 个 = 行数（1:1）** |
| 被 ≥2 行认领的目标组 / 行数 | 25 组 / **56 行**（**且无 `multi-claim` 注记**） | **0 组 / 0 行** |
| `note=multi-claim` 行数 | 16（全是片内撞的） | **75**（跨片共靶全部在内） |
| 这批行里"必错"的下界 | **≥31 行**（56 − 25，§35.4 引审计原话） | **0**（这 75 行已不再是高置信） |

**那 25 组 / 56 行现在怎么样了 —— 全部降档，一行没删：**

* 全局重算看到的共靶比旧夹具更多：**30 组 / 75 行**（旧夹具只看得见 25 组 / 56 行）。
  多出来的 5 组里，**3 组**是"组内只有 1 行是高置信、其余认领者早被**同片**闸门降过档"，
  另 **2 组**更彻底 —— 组内高置信 0 行（全被同片降光了）：旧夹具上完全看不出矛盾，全局一眼就看出来。
  组内行数分布：2 行 ×23 组、3 行 ×4、4 行 ×2、**9 行 ×1**。
* 这 75 行**全部**变成「推断同源」+ `note=multi-claim`：其中 **59 行**原本是「高置信」，
  另 **16 行**原本就被同片闸门降过档（保留原状）。
  两个可核的见证：① 审计 159 §6 点名的 Windows `0x1800ead70`，3 个够分的认领者
  （`0x6dda80` 0.7471 / `0x6d55e0` 0.7264 / `0x6baef0` 0.6855）**全部**降到推断同源 + `multi-claim`；
  ② 最大的共靶组是 **9 个 Linux 函数抢 Windows `0x1804444c0`**（`size=32`、`score=0.6845`、
  `margin=0.1101` 九个**一模一样** ⇒ 典型的 32 B ICF 体组；另有 1 个 0.6008 的也在候选里），
  这 9 个全部降为推断同源。
* 2,803 − 59 = 2,744，再加 **+1** 才是 2,745：档位现在按**发布精度**（夹具里的 4 位小数）判，
  旧版按内存里的全精度浮点判 ⇒ 12,736 行里有 **3 行**的真值正好在门槛内侧、打印出来却被四舍五入
  到门槛上（`0x7aa8c0`、`0x921fa0` 的 `margin` 印成 `0.0500`，`0x936d40` 的 `score` 印成 `0.5000`），
  三行各升一档，净 **+1**。这样**夹具用自己的 `score`/`margin` 列
  就能复算出自己的档位**（实测 0 行不一致），不依赖"跑的时候内存里是多少"。
* 复核方式（任何人不看代码也能查）：高置信行的 `match_addr` 互不相同（2,745 行 / 2,745 个目标，
  `sort | uniq -d` 为空），且每一行 `size<256 B` 必带 `small-uncalibrated`、
  每一行 `multi-claim` 必是「推断同源」。

### 35.5.2 去泄漏重训后重出夹具（**本代**，2026-11-09）

`$PY tools/callgraph_fingerprint.py runall --shards 8 --jobs 8`：全量 12,736 切成 8 片并发跑
（**池墙钟 191.7 s / CPU 1,504 s = 7.8×**）+ `merge` 全局判档，重出
`fixtures/callgraph_fingerprint.tsv` = **12,736 行 × 16 列**（列口径不变，见下表）。

| 档位 | **本代（去泄漏）** | 旧代（含泄漏） | 变化 |
|---|---|---|---|
| **高置信同源** | **2,399**（18.8%） | 2,745 | −346 |
| 推断同源 | **1,092**（8.6%） | 528 | +564 |
| 歧义（打平） | **2,689**（21.1%） | 5,591 | −2,902 |
| **未知** | **6,556**（51.5%） | 3,872 | +2,684 |
| 合计 | 12,736 | 12,736 | — |
| 高置信落在多少个 Windows 目标上 | **2,399 个 = 行数（1:1）** | 2,745（1:1） | — |
| `note=multi-claim`（全局单射降档） | **82** | 75 | +7 |
| 高置信里 `size<256 B`（`small-uncalibrated`） | **514** | 610 | −96 |

**三个必须一起看的事实**：

1. **"未知"翻倍、"歧义"减半**：去泄漏后分数整体下移（全表 `score` 中位 **0.603 → 0.485**，
   高置信档中位 0.793 → 0.761），落到 0.50 以下的行按定义进「未知」。**这不是匹配器变笨**，
   是同一批候选的分数不再被文件名串抬着。
2. **高置信只掉 12.6%**（2,745 → 2,399）：档位主要靠 `margin`（§35.4），
   "第一名明显领先第二名"的行还是同一批 ⇒ 泄漏抬的是**分数**和**排序**，不只抬置信度。
3. **旧夹具的 `match_addr` 有 30.9% 是错的**：逐行对比 12,736 行，档位变了 **4,059** 行，
   **top-1 目标换了 3,937 行**（30.9%）。⇒ 旧夹具的"配对"不能再用，不只是"精度打折"的问题。

高置信行的体量分布：<64 B **19**、64–256 B **495**、256–1,024 B **1,409**、1,024–4,096 B **402**、
≥4,096 B **74** ⇒ **514 行（21.4%）在 <256 B**，引用时必须连 `small-uncalibrated` 一起引。

结构角色（这是本节给的第二个东西，与匹配无关）：12,736 个里 **6,711 个有观测到的被调者**、
**5,585 个有观测到的调用者**、**2,201 个引用了结构字符串**（含 `Location` 文件名的原始串是 3,041 个，
本代夹具的 `nstrs` 记的是前者）；**4,475 个两边都没有**
（0 个被调者、0 个调用者 ⇒ 调用图对它们没有任何信息，见 §41.6 第 1 条）。

夹具 `fixtures/callgraph_fingerprint.tsv` 的 16 列：

```
linux_addr  size  ninsn  hist_hash  ncallees  ncallers  nstrs
match_build  match_addr  score  margin  tier  android_cand_addr  android_cand_score  bsig  note
```

* `hist_hash` = 助记符直方图的稳定 hash（`PYTHONHASHSEED` 无关，可跨 run 比对）；
* `match_build` 恒为 `win`（同 ISA 那一份）；`match_addr` 是 **Windows 2.0.60 的 VA**（ImageBase 0x180000000）；
* `android_cand_addr` / `android_cand_score` 是跨 ISA 的候选，**实测 top-1 只有 6.5%，不是证据**，
  只作"结构角色"参考（列名里带 `cand` 就是为了防止有人把它当结论）；
* `nstrs` = 引用到的**结构**字符串数（本代起**扣掉一切 Rust 源文件路径**；含泄漏的原始串数要看 `probe`）；
* `note` = `small-uncalibrated`（体量 <256 B，精度未校准）/ `multi-claim`（被多目标认领，已降档）。

### 35.6 四个负结论（不写清楚，后人会重走一遍）

1. **调用图指纹在这批数据上贡献 0 —— 与上一轮（`sym_match` §"为什么调用图几乎没用"）一致，
   旧代在 52k 候选池上验过一次，本代**去泄漏网格第二阶段**又验了一次**。** 旧代证据：
   `size+hist+cbsig` = 23.5%、`size+hist+rbsig` = 23.5%，与"只用 `size+hist`"的 23.5% **一模一样**；
   被调者**尺寸**多重集更糟，单独加成会把 top-1 从 23.5% 打到 **3.0%**。
   本代证据（`tune3` 阶段 2，32 组）：在最佳配置上叠 `callee` / `ncal+ncall` / `cbsig+rbsig`，
   调参半 79.5%~81.9%（不叠是 81.9%）⇒ **一格不涨、常常更差**。
   **为什么是 0**：Linux 侧被调者的"尺寸"由 Ghidra 起点表反推（下一个起点减本起点，含尾部 padding），
   Windows 侧由 `.pdata` 的精确 `begin/end` 给出 —— 两套边界口径系统性不同，真配对的
   `callee_sizes` 相似度**中位数是 0.000**（§41.2 F5）。调用图只在**同一份构建内部**有意义。
2. **跨 ISA（Linux↔Android）不可匹配。** 最好的一组（`size + caller + ncall`）留出半 **6.5%**，
   把 §41.2 的 14 类归一 `cls` 直方图加进去也是 0.6%~10%。原因：arm64 与 x86 的指令构成、
   内联决策、`ninsn` 与 `size` 的比例都不同，`size` 比虽然还贴着 1（p05/p95 = 0.78/1.28），
   但"形状"这一层信息不足以在 12,609 个候选里定位。⇒ **Android 那份构建只能用于"角色"和
   `Location` 桥，不能用于结构配对。**
3. **"形状相同 ≠ ICF"。** 本节用**机器码 hash** 判 ICF：Linux 13,263 个函数里只有
   **119 组 / 548 个地址**是真·逐字节相同（Windows 128 组 / 452 个）。而 348 个正对照里
   `bsig` 相同的是 **0/166**（调参半），`seq_hash`（整条助记符序列）相同的也是 **0/166**
   —— ⇒ 跨构建**永远不要**指望"序列一模一样"，能用的只有三元组草图（真配对 gram Jaccard 中位 **0.724**）。
4. **精确助记符序列（`seq_hash`）作为特征完全无效**（0/166 命中，已在 `W_SAME` 里弃用），
   但它的**三元组集合**（`gram`）是本节最出力的特征（74.7% vs 23.5%）。这两件事必须一起说，
   否则会被误读成"序列有用"。

### 35.7 诚实边界（这条比覆盖率重要）

1. **它不给出名字。** 产出是"同源候选 + 结构角色"，名字仍然只有 §37/§39/§40 的那 348 个。
2. **98.0% 是对"已定名的 348 个"测的，不是对 12,736 测的。** 两者的体量分布差得很远：

   | `size` 桶 | ~~正对照 348 个里~~ **调参半 166 个里**（审计 159：原表头写错了口径，0+11+98+40+17=166；全部 331 个是 **0/27/185/90/29**） | 12,736 个里 | **本代** top-1 调参半 / 留出半（旧代含泄漏的调参半列已作废） |
   |---|---|---|---|
   | <64 B | 0 | **2,948（23.1%）** | **无样本**（两侧都没有 <64 B 的正对照） |
   | 64–256 B | 11（6.6%） | **4,546（35.7%）** | **63.6%（n=11）/ 62.5%（n=16）** |
   | 256–1,024 B | 98（59.1%） | 4,110（32.3%） | 79.6%（n=98）/ 69.0%（n=87） |
   | 1,024–4,096 B | 40（24.1%） | 1,006（7.9%） | 85.0%（n=40）/ 76.0%（n=50） |
   | ≥4,096 B | 17（10.2%） | 126（1.0%） | 100%（n=17）/ 100%（n=12） |

   ⇒ **12,736 里有 58.8% 的函数在 <256 B 这一档，而这一档的精度没有实测支撑**
   （正对照调参半 11 个样本测出 63.6%，**审计 159 补：留出半 16 个 81.2%，两半合计 20/27 = 74%**）。所以夹具里这 **514** 个"高置信"行都带
   `note=small-uncalibrated`，**要引用它们时必须连这条注记一起引用**。
3. **没有一条能升到「逐位验证」。** 2,399 个高置信里 `bsig` 与被匹配函数相同的是 **0 个**
   —— 跨构建连"同一份机器码"都没有，所以全部是**推断**。
4. **`margin` 门槛会吃掉覆盖率。** R4 在正对照上只覆盖 **72/165 = 43.6%** 的**已知有真值**的函数
   （旧代含泄漏时是 98/165 = 59%）；12,736 上的 18.8%（旧代 21.6%）更低，是因为目标集合里小函数更多
   （见第 2 条），不是"匹配器变差"。
   ⚠ 也就是说：**"高置信档 95.8%"这个数只覆盖 43.6% 的真值行**，另外 56.4% 要么答错、要么不敢答。
5. **没做的部分**：① Windows `early2026` 的配对只测了准确率（52.9%），**没有**给 12,736 出结果
   —— 它连 80% 都不到（而且它是**另一个版本**，行号/内联都漂了）；② Android 只出了候选列，
   没有参与档位判定；③ 12,736 里的调用者/被调者只做了直接调用（`call rel32` / `bl`），
   **函数指针派发没有追**（`AGENTS.md`「调用图会骗人」那条），所以"有调用者 5,585 个"是**下界**。
6. **已知失败模式：同模块近孪生会被判成高置信（`docs/159` §7）。** 同一控制器里两个只差**一个
   贴图名常量 / 一个关卡号**的兄弟函数，`hist`/`gram` 完全一样、`strs` 几乎一样，
   `consts` 又不收 <0x100 的立即数 ⇒ 分数几乎相同，只能靠 `margin` 撞运气。
   实测的错例：`update_names_button_texture` 被判成 `update_view_function_button_texture`
   （得分仍是**高置信**）；`setup_level_17` ↔ `setup_level_19` 则被 `margin` 降到了歧义。
   ⇒ **引用高置信行时，若目标落在"同模块成对/成串的兄弟函数"里，必须逐条核名字**（这正是
   §35.0 口径里"逐条待核"的含义）。
7. **天花板（本代最该记住的一条，证据在 §35.3.1 ⑤）**：302 组结构权重网格在调参半上最高 82.5%，
   但**留出半全部落在 72.7~73.3%**；13 个结构特征怎么组合都过不去，只有把 `Location` 文件名
   加回来才回到 85.5%。再加目标集合 58.8% 在 <256 B（该桶实测 62.5%），
   ⇒ **12,736 上的期望准确率低于 72.7%，量级 ~65%。结构指纹的能力到这儿为止**，
   再想往上只能引入**新证据来源**（机器码级对拍、常量 xref、字符串语义），不是再调权重。
   ⚠ **这条"新证据来源"的建议已被 §43 执行完毕**：常量 xref（`scal`，全部立即数）把留出半
   **72.7% → 76.4%（预注册选中）/ 78.2%（并列桶最高）**，机器码操作数形状 +2.5、字符串语义 **+0.0**
   ⇒ **73% 不是天花板，但 78% 很快到顶，80% 没过**。§35 的 13 个特征与本节所有数字**不变**。
8. **`report` 打印的"348 个体量中位 624 B"是 354 个上的数**（`docs/159` §0 引的就是它）。
   本版把标签口径改对了：`named_linux()` = 354（三份夹具名字并集），正对照用的 348 是再 ∩527，
   其体量中位是 **640 B**。两个数都在"已定名那一批"里，不影响任何结论。

### 35.8 与既有章节的关系（不改正文，登记在这里）

* §37 / §39 / §40 的 348 / 527 / 179 三个数本节**复算过且一致**（348 = 354 ∩ 527；
  527 = 引用 `src/*.rs` `Location` 的函数）。本节不新增名字，也不改它们的结论。
* §40.3 的 **98.8%/100%** 与本节基线 **72.7%**（引用口径 **76.4%**，见本节开头的「§35 口径块」）不矛盾，但**不能混着引用**：那是两个不同的实验。
  §40 的候选池是"**同 `Location` 键 + 有名**"的几选一（`unnamed_attrib.Matcher.candidates`），
  本节是**整份构建 51,985 个函数**里排第一（窗口内候选数中位 6,806）。池子大小差三个数量级。
* `.agent-work/` 下的缓存（`.agent-work/cfgfp/*.pkl`）**不是证据**，删了用 `build` 重扫即有。

### 35.9 一条命令复算

```bash
$PY tools/callgraph_fingerprint.py build                      # 扫四份构建（约 5 min，缓存 $CFGFP_CACHE）
$PY tools/callgraph_fingerprint.py verify                     # 正对照：分半 top-1/top-5（本代 81.9 / 72.7）
$PY tools/callgraph_fingerprint.py ablate --jobs 15 --coverage # **去泄漏消融表**（§35.3.1 ②，两半都报）
$PY tools/callgraph_fingerprint.py tune3  --jobs 12           # 权重网格（**只读调参半**，162 组）
$PY tools/callgraph_fingerprint.py tune3  --jobs 12 --holdout 8 \
    --axes "size=0.25,0.5,1.0;gram=1.5,2,3,4;consts=0,0.25,0.5;caller=0,0.2,0.5"   # 细化 + 留出半敏感性
$PY tools/callgraph_fingerprint.py calib                      # 分数门槛 / 档位规则 / 体量分桶 / 单射负对照
$PY tools/callgraph_fingerprint.py runall --shards 8 --jobs 8  # **全量 12,736 并行 + merge（池墙钟 192 s）**
$PY tools/callgraph_fingerprint.py report                     # 指纹库规模 + 目标集合体量分布 + 档位分布
$PY tools/callgraph_fingerprint.py probe 0x3a2e10             # 单函数：四份构建的指纹并排看
# 复现**旧代含泄漏**的 84.2%（只为对照，不许再当结论）：
$PY tools/callgraph_fingerprint.py verify --weights "hist=0.5,consts=0.5,strs=0.2,strs_s=0"
```

`--jobs N` 是**进程池**（fork，子进程共享父进程已载入的指纹库；本机 32 线程 ⇒ 12~15 路最划算）。
**并行不改任何数字**：`--jobs 1` 与 `--jobs N` 输出逐位相同（受控实测 8 组配置 154.7 s → 23.0 s = 6.7×；
网格阶段 1 = 10.1×、消融表 = 14.7×、全量 8 片 = 7.8×，见 §35.3.1 ⑥）。
内存：`linux+win` 两份指纹库 + 候选池约 **0.95 GB**/进程（fork 后大部分是共享页）。

`$PY` = 带 capstone 5.x 的 Python（本机是 `.reference/venv/bin/python`；**只有 `build` 需要 capstone**，
其余子命令只读缓存、标准库即可）。缓存键带 `CACHE_VERSION=cfgfp-v5`
（v5 = `strs` 拆成「原始」与「去 `.rs` 路径」两份；v4 的缓存**没有** `strs_s`，加载会直接报错而不是静默降级）。

> **审计 159 §1 的复算命令是坏的（2026-11-08 已修）**：`win` / `win_old` / `FUNCSTARTS` 三个路径
> 写死在已经不存在的目录里（`.reference/windows/graphwarrust-*.dll`、
> `.reference/upstream/analysis/funcstarts_ghidra_va.pkl`），`load_fp()` 直接 `T.die`；
> `probe` 另有一个 `KeyError: 'locs'`（读了不存在的键）也必崩。现在：
> ① 三个路径走 `_first_existing()`（环境变量 `GW2_WIN_DLL` / `GW2_WIN_OLD_DLL` / `GW2_FUNCSTARTS`
> → `.reference/steam/...` → 旧路径），函数起点表直接用 `sym_match._find_funcstarts()` 的上溯；
> ② `probe` 改读 `locrefs`。⇒ **上面这段现在原样可跑**（本机实测：`build` / `verify` / `tune2` /
> `calib` / `report` / `probe` + 8 片 `run` + `merge` 全绿，数字逐位复现）。
> 分片那一步的 `tier` 列**只是临时的**：`--shard`/`--limit` 只看得见自己那批目标，
> 所以单射闸门在 `run` 里必然只能算本片；**落地夹具一律走 `merge`**，它会对全量重算档位与闸门。
改了特征口径就必须抬版本号，否则会静默吃旧缓存（`sym_match` §36.0 踩过这个坑）。
**复跑是确定的**：本轮 8 片全部重跑后，新夹具与旧夹具逐行对比，除 `tier`/`note` 两列外
**14 列逐字节一致**（`docs/159` §6.1）；`merge` 连跑两次输出也逐字节相同
⇒ 结果不随 `PYTHONHASHSEED` 变（§39.7 的坑）。
**本节没有一个数字来自"跑测试"**：`cargo test` 是回归保护，不是复原证据（`AGENTS.md` §0.2）。

### 35.11 后记：逐特征**取值范围审计**（2026-11，任务 63，详见 §44）

> 本节（§35）的所有数字都是**"13 个结构特征、没有 `scal`"**那个口径下的。任务 63 把 16 个特征的
> **取值域**逐一审过并逐个实测，下面五条是**对本节口径与数字的更正**，引用本节时请连这条一起引：

1. **`consts` 的边际贡献（本节 §35.2/§35.3.1 写"关掉两半各掉 1.8 / 1.2 点"）在 `scal` 在场时是
   0.0 / 0.0** —— 留出半 78.2% → 78.2%（逐格相同，`LOO-consts`，§44.3）。
   ⇒ `consts` 保 0.25 的辩护词（"它是真出力"）只在**没有 `scal`** 的配置上成立。
2. **`callee`/`ncal` 是**负**信号**（真配对 sim 均值 0.021 < 同窗口随机 0.105）：被调者个数在真配对之间
   差得比随机还远（内联决策跨构建不同）。**`cbsig`/`rbsig` 两侧非零率都是 0%**（整函数 sha1 跨 LLVM
   构建不可能相同）⇒ 这两列权重 0 是**结构上不可能**，不是"没试"（§44.1）。
3. **天花板**：本节 §35.3.1 ⑤ 的"13 个结构特征怎么组合都过不去 73.3%"**仍然成立**；
   但 §43 的 `scal`（常量 xref）把它抬到 **76.4%（预注册选中）/ 78.18%（并列桶最高）**，
   而任务 63 的 318 组配置**没有一组超过 78.18%**，
   并且 **78.18% 的 95% CI = [72.12%, 84.24%]**（n=165，§44.4）⇒ 说"73% 是天花板"已作废，
   说"78% 是天花板"要带 **±6 点**。口径见本节开头的「§35 口径块」。
4. **特征重要性（拿掉它留出半掉多少）**：`gram` **7.3 点** ＞ `scal` **5.5 点** ＞ 其余 **0.0**
   （`size`/`consts` 是 0.0，另外 11 个特征"加进去逐格不动"）⇒ 只有两个通道有效，§35.2 的 13 列里
   有 11 列在这批数据上是**冗余列**。
5. **`consts` 的 <0x100 洞**（§35.2 F4 的取值域）是本节自己写下的"只收 ≥0x100"，任务 57 从这里捡到
   +5.5 点；任务 63 又把剩下三个同类洞（`|v|<2` 的 0/±1、`>32 位` 的 64 位常量、`stok` 的 2 字符 token）
   全部补上实测 —— **都不涨**（9 组 `FILL-*` 与 REF 逐格相同），见 §44.2/§44.3。

### 35.12 已知的系统性失效：**关卡闭包族** —— 族内 **14/27 = 51.9%** vs 族外 **407/454 = 89.6%**，Fisher **p = 2.6e-6**，错的 **19/19** 全在族内（2026-11，任务 75；原始记录 §48.4 与 `docs/160` §160.12）

> **这是 §35.7 第 6 条（同模块近孪生）在「整整一族」上的形态。** 那一条说的是"某一对兄弟函数会互相认错"；
> 这一节说的是：**有一族函数结构指纹整体失效**，而且**另一类证据（campaign 关卡表）恰好能把它标出来** ——
> 所以它是**引用准确率、规划命名工作时必须先知道的一条已知边界**，不必每次重推。
>
> **人群与打分器（不写清就会和别节的口径打架）**：人群 = §46 的 **v2 正对照（975 条真值）的留出半 481 行**；
> 打分器 = §48 的 **REF（`W_SAME + scal=0.25`，§43.4 预注册）**，它在全留出半上 **421/481 = 87.53%**
> （与 §46 逐位复现）。这**不是**本节口径块那个 n=165 的人群，因此**不改变**口径块的 76.4 / 78.2 ——
> 87.53 / 88.15 属于 §46 的 v2 人群口径，本节只在与族内 51.9% **对照**时引它们；§35 的**引用值仍是口径块的 76.4%**。
> 「关卡闭包族」这个划法来自 campaign 关卡表（§48.2）：21 段关卡描述的 rel32 xref **21/21** 落进
> `0x4ad380`（关卡数据表），逐位解码得 **52 个「地址→用途」**，其中 **45** 个落在已定名的 975 里、
> **7** 个落在 12,736 里 —— 被这 45 个锚覆盖到的真值行，就是这个"族"的可观测部分。

```text
被 campaign 关卡表锚住的 27 行：  14/27  = 51.9%   Wilson95 [34.0, 69.3]
族外其余 454 行：                407/454 = 89.6%   Wilson95 [86.5, 92.1]
Fisher 精确检验                  p = 2.6e-6
错的 19/19 全部落在同一批关卡闭包（近孪生）
```

| 项 | 数 | 档位 |
|---|---|---|
| campaign 锚住的留出半行 | **27**（= 留出半的 **5.6%**） | **观测**（`fixtures/evidence_holdout75.tsv`，`tools/evidence_swap75.py holdout`） |
| 其中 top-1 正确 | **14/27 = 51.9%** —— 比族外**低 37.7 点** | **观测** |
| 族外 454 行 | **407/454 = 89.6%** | **观测** |
| Fisher 精确检验（2×2：14/13 vs 407/47） | **p = 2.6e-6** ⇒ 不是小样本噪声 | **观测** |
| 错的 19 条里 top-1 落在**同一批锚的 Windows 对侧** | **19/19** | **观测** |

**19 与 13 不要弄混（本节最容易读错的地方）**：975 里被锚住的是 **45** 行（两半合计），REF 下
**26/45** 正确 ⇒ 错 **19** 条，这 19 条**全部**落在同一批锚的对侧；而 **51.9%** 是**留出半那 27 行**的比例
（调参半 `12/18 = 66.7%`，只作参考、不参与选择）。两个数说的是两件不同的事。

#### 35.12.1 为什么这一族"分不开"（近孪生）

* **族内是「同一份关卡构造代码换常量」**：21 关 = 21 个 arm → 13 个 arm 函数 + 20 个布局闭包 + 6 个开场闭包
  （§48.2 的逐位解码）；名字里的关号与数据表关号 **39/39 逐位一致、零反例**。**逐位**。
* **指纹能认出"这是关卡闭包"，认不出"是第几关"**：族内 `hist`/`gram` 几乎完全相同、`strs_s` 也几乎相同；
  区分它们的只有少量常量（关号、贴图名一类）。而这一族是在 **`scal` 已经打开**时测的
  （`scal` = 全部立即数，§43 把它从 72.7 抬到 76.4），族内仍只有 **51.9%** ⇒ **"再多补常量"这条路在这一族上
  已经试过、不够**（§44.3 的 9 组 `FILL-*` 与 REF 逐格相同，是同一方向的旁证）。
  **推断** —— 缺的证据是**族内逐对的分数分布**（§48.4 ②，本轮没测）。"错全部落在族内"是**观测**，
  "落不到具体第几关"是**推断**，两句不许合成一句。
* **错成什么样**：top-1 是**同族的另一个闭包**（如 `0x49e880` 被认成 `setup_level_0` 的另一个闭包）；
  `setup_level_17` ↔ `setup_level_19` 只能靠 `margin` 撞运气（§35.7 第 6 条，`docs/159` §7）。**观测**（19/19 的落点）。

#### 35.12.2 对后续工作的约束（这一节真正要挡住的三种做法）

1. **不许再用"结构相似度"给关卡侧函数命名。** 在这一族里**"高置信"没有意义**：§35.7 第 6 条已实测过
   "高置信且错"（`update_names_button_texture` 被判成 `update_view_function_button_texture`），本节把它的
   **规模**量了出来 —— 27 行错 13 行、19 条错**全部**落在族内。⇒ 关卡侧的候选列表**不能**按分数排序后
   直接当名字用；要命名只能靠 **campaign 表那类非结构证据**（数据表 → 地址 → 用途）。
2. **campaign 表只能当锚/标签，不能当特征。** 两侧覆盖率 **45/975 = 4.62%** vs **7/12,736 = 0.05%**，
   **84× 偏斜**（偏斜方向是"已定名那侧"）。把它塞进 `score_same`，就是拿"这一行是不是关卡代码"当判别信号
   —— 与 `strs`（`Location` 文件名：正对照 **348/348** vs 目标 **0/12,736**）**同一类错误**，只是没那么极端
   （§48.3；41 号纪律：单侧特征不许用）。
3. **引用全量 headline（87.53% / 88.15%）时必须说明它主要由「族外」决定。** 这一族把整体的"差一点"
   换成了"某一族系统性失效"：族外 **89.6%**、族内 **51.9%**，全量 headline 只是把两者平均掉。
   任何"用结构相似度给关卡侧出候选 / 命名"的计划，先读本小节再动手。

#### 35.12.3 诚实边界

1. **27 行是小样本**（**1 个样本 = 3.7 点**）。它**不能**给 12,736 做点估计；能说的只有
   "显著低于族外（**p = 2.6e-6**）"这一条（§48.6 第 4 条）。
2. **族内比例只在 REF（421/481 = 87.53%）上算过。** 同一留出半上的 **88.15%（424/481，§46 / §160.10.2）**
   是**另一组权重**，它那 27 行上的族内比例**没有测** ⇒ 对 88.15% 只能说"形态同构"（**推断**），
   不能说"也是 51.9%"。缺的证据就是"在该配置上重算这 27 行"。
3. **Windows 侧的 campaign 解码没做** ⇒ 那 7 个没名字的能不能配到对侧是**未知、不是不能**（§48.6 第 1 条）。
4. **这一族接受现状可能是现实解**（**推断**）：结构指纹对近孪生无能为力，而 campaign 表只能覆盖 27 行；
   要真分开，缺的是**非结构**的关卡级证据（关号、数据表槽位），不是又一批结构特征。

#### 35.12.4 复跑

```bash
export PY=<venv>/bin/python CFGFP_CACHE=<v6 缓存目录> GW2_SO=<.reference>/game/libgraphwarrust.so
$PY tools/evidence_swap75.py holdout --out fixtures/evidence_holdout75.tsv   # 27 行子群 + Fisher（约 2 min）
```

数字落点：`fixtures/evidence_holdout75.tsv`（9 行 `check/value/detail`，本小节每一个数都在里面：
`holdout_top1_REF` / `anchored_half_holdout` / `rest_half_holdout` / `errors_inside_anchor_set` /
`campaign_anchored_rows_in_truth` / `campaign_anchored_rows_correct`）。

### 35.12b **顺序轴的分域结论**：族内 **84%**、族外 **11%**（协调方独立复算，2026-11-10）

> 93 号做了"全序列单调对齐"（arm64 `.symtab` 顺序 + 体量 ⇒ x86），**全局只有 20.9%**，
> 报告据此判"顺序轴也输了"。我用独立打分器（`tools/verify_seq_align.py`）重算后，结论要**按域拆开**写：

```text
对齐表 `fixtures/seq_align_conv93.tsv`（13,263 行；9,607 行被赋了 arm64 符号）
留出：`fixtures/name_to_addr.tsv` 里**有地址**的真名 326 条
按 tier 分：A 57/69 = 82.6% ｜ B 8/39 = 20.5% ｜ C 3/50 = 6.0% ｜ none 0/168 = 0%
**再按"是不是近孪生族（关卡/战役侧）"拆**：
   近孪生族  37/44 = **84%**（其中 tier A **28/28 = 100%**）
   其它      31/282 = **11%**
```

⇒ **顺序轴不是"输"，是"只在近孪生族上赢"**：那一族结构指纹只有 **51.9%**，而顺序轴 **84%**。
⇒ 与 §35.12 的"两类证据盲区互补"完全吻合：**结构指纹打不动的族，顺序+体量打得动**。
⚠️ 但**别把它当成"给 12,736 定名"的手段**：族外 11%，即全库 20.9%，远低于指纹基线 76.4%。

### 35.12c 混合定名器：族内 **56.8% → 95.5%**（可部署域 57.8% → 93.3%），族外**掉 1 行**（2026-11，任务 97；预注册 commit `6a85b1e`）

> **一句话**：把 §35.12b 的顺序轴**只在指纹失效的那一族里**接上 —— 族内 44 行 **25/44 = 56.8% → 42/44 = 95.5%**
> （可部署域 D2：**26/45 = 57.8% → 42/45 = 93.3%**），族外**可部署域逐格相同**、**标签域 −1 行**（位置已定位，见下）。
> 规则只有三条：**族（campaign 锚） ∧ 顺序轴 tier A ⇒ 顺序轴；其余 ⇒ 指纹；两轴冲突只报不裁**。
> **档位**：留出数字 = **观测**（可直接复算）；"能不能推广到 13,263 行" = **推断**（缺的是目标集合的独立真值）；
> 族外 1 行回退 = **观测**（单行，不构成统计结论）。

> **工具**：`tools/hybrid_names.py`（`build` / `eval` / `selfcheck` / `prereg`）
> **规则（先写后验）**：[`fixtures/hybrid_names_prereg.md`](../fixtures/hybrid_names_prereg.md) + `fixtures/hybrid_names_prereg.sha256`
> —— 工具与规则**先 commit（`6a85b1e`）**，留出验证在**之后**跑；该 commit 之后只补过一张**逐行审计表**（输出，不改规则）
> **夹具**：[`hybrid_names.tsv`](../fixtures/hybrid_names.tsv)（13,263 行：mode / 名字 / 置信 / 依据）、
> [`hybrid_names_eval.tsv`](../fixtures/hybrid_names_eval.tsv)（三列 × 五域，含 Wilson95）、
> [`hybrid_names_holdout_rows.tsv`](../fixtures/hybrid_names_holdout_rows.tsv)（留出 326 行逐行审计）、
> [`hybrid_names_conflicts.tsv`](../fixtures/hybrid_names_conflicts.tsv) / [`..._holdout.tsv`](../fixtures/hybrid_names_conflicts_holdout.tsv)（冲突表）

**人群与口径**（三个数都写死，免得和 §35.12 / §35.12b 打架）：留出 = `fixtures/name_to_addr.tsv` 里**有地址**的真名
**326** 条；判据 = 规范名 `module::Type::method` **严格相等**（无名字 = 未命中）；指纹列 = **REF**（`W_SAME + scal=0.25`，
§43.4 预注册选中）**top-1 搭档的 Windows 符号名**（地址口径的交叉复算见本节末）。两个域**都报**：

| 域 | 定义 | 行数 |
|---|---|---|
| **D1 标签域** | 真名 `method` 含 `level` / `campaign`（= §35.12b 那 44 行的定义本身）。**用了真名 ⇒ 只用于测量，不进产出** | 44 |
| **D2 可部署域** | `x86_addr ∈ fixtures/campaign_anchors75.tsv`（campaign 数据表 xref 的 52 个锚，**不读名字/分数**）⇒ **产出表用它** | 45 |

#### 三列对照（D1 标签域，n=326）

| 采用来源 | **族内 44 行** | **族外 282 行** | **总体 326 行** |
|---|---|---|---|
| **纯指纹**（REF） | 25/44 = **56.8%** [42.2, 70.3] | 247/282 = **87.6%** [83.2, 90.9] | 272/326 = **83.4%** [79.0, 87.1] |
| **纯顺序**（93 对齐） | 37/44 = **84.1%** [70.6, 92.1] | 31/282 = **11.0%** [7.8, 15.2] | 68/326 = **20.9%** [16.8, 25.6] |
| **混合（本表）** | **42/44 = 95.5% [84.9, 98.7]** | 246/282 = **87.2%** [82.8, 90.6] | **288/326 = 88.3%** [84.4, 91.4] |

**D2 可部署划分**（族内 45 / 族外 281）：指纹 **26/45 = 57.8%** ｜ 246/281 = 87.5%；顺序 **37/45 = 82.2%** ｜ 31/281 = 11.0%；
混合 **42/45 = 93.3%** ｜ **246/281 = 87.5%（与指纹逐格相同）**。
**可比子集**（两轴都给出名字的 98 行）：族内 37 行 —— 指纹 18/37、顺序 **37/37**、混合 35/37；族外 61 行 ——
指纹 58/61、顺序 31/61、混合 57/61；总体 混合 **92/98 = 93.9%**。

#### 三条必须一起读的话

1. **族外那 −1 行在哪、为什么**：`0x466c40`（`GraphwarLevelGenerator::generate_terrain`）被 campaign 锚住（**D2 族内**）
   但方法名不含 `level`（**D1 族外**）⇒ 规则把顺序轴接上，而那行的顺序轴猜成 `weak_caller::WeakCaller::call`（错）、
   指纹是对的。⇒ **D1 口径**族外 87.6% → 87.2%；**D2（可部署）口径族外一行不掉**。预注册的"族外不掉"在**可部署域成立**、
   在**标签域差 1 行**——两个数都列出来，不挑好看的那个。
2. **族内剩的 2 行全是"规则自己挡住的对"**：`0x4a2dc0`（`setup_level_7`，tier **B**）、`0x4a91b0`（`setup_level_16`，
   tier **C**）—— 这两行顺序轴**都对**，但 R1 只授权 tier A。若整族都改用顺序轴，族内反而降到 **37/44 = 84.1%**
   （tier A 之外顺序轴 9/16 vs 指纹 14/16）⇒ **tier A 这道闸是干活的**：42（按档位分流）> 37（整族换轴）> 25（纯指纹）。
3. **族内难度是分层的**：tier A 的 28 行指纹只有 **11/28 = 39%**，tier A 之外 16 行指纹 **14/16 = 87.5%**
   ⇒ 真正打不动的是"同一份关卡代码的闭包/克隆对"（tier A 上顺序轴 28/28 = 100%），不是整个关卡侧。

#### 冲突表（R3：**只报不裁**，没有"看分数裁决"这条规则）

留出 326 行里两轴都给出规范名且**不相等 51 条**（D1 族内 19 / 族外 32）。分布极干净：
**族内 19 条里顺序轴对 19/19、指纹对 0**；**族外 32 条里指纹对 29、顺序轴对 2、都错 1**。
⇒ 冲突本身不是噪声，它**就是"按域分流"的对照**。典型 3 例（`fixtures/hybrid_names_conflicts_holdout.tsv` 逐条）：

| x86 | 顺序轴（tier） | 指纹（REF） | 真值 | 采用（规则） |
|---|---|---|---|---|
| `0x49e880` | `setup_level_1`（A） | `setup_level_0` | `setup_level_1` | order ✔ |
| `0x4a2dc0` | `setup_level_7`（**B**） | `setup_level_4` | `setup_level_7` | fp ✘（R1 只管 tier A） |
| `0x466c40` | `WeakCaller::call`（**A**） | `generate_terrain` | `generate_terrain` | order ✘（D2 族内 + tier A） |

#### 13,263 行输出表长什么样（**R4 的代价写清楚**）

`fixtures/hybrid_names.tsv`：**mode=order 31 ｜ mode=fp 1,558 ｜ mode=none 11,674**；冲突**全库 202 条**
（其中落在留出 326 行里的 **51 条** = 上表）。`none` 这么多**不是规则写错**：R4 规定"采用源给不出本 crate 的
规范名 ⇒ `none`、不回退"，而指纹的 top-1 搭档在这些行上主要落在 **`std` / `godot_core` / `regex_automata`**
一类库里函数上（13,263 行的 top-1 只落在 **7,612 个不同**的 Windows 地址上，其中只有 **629** 个是本 crate 的符号）
—— 转一个库函数的名字对"还原源码"没有意义，所以宁可空着。⇒ 这张表的定位是**把两条轴的分工写死并可复算**，
不是给 13,263 行都发名字；**真能带走名字的规模是 1,589 行**（order 31 + fp 1,558）。这是**观测**。
（52 个 campaign 锚里：31 行走 order、21 行走 fp；`none` 全部落在 D2 族外。）

#### 结论：**族内可从 51.9% 提到 95.5%**（同口径本表 56.8% → 95.5%；可部署域 57.8% → 93.3%），代价 = 族外 1 行

**诚实边界（四条，都是本节自己写下的）**

1. **51.9% 与本表的 56.8% 是两套人群/口径**：51.9% 是 §35.12 的"REF **地址口径** · v2 留出半 **27 行**"；本表是"名字口径 ·
   326 行里的 **44 行**"。所以**同口径的对照是本表的 56.8%**，51.9% 只作外部先验。地址口径交叉复算
   （`CF.control_pairs` 真搭档，303 行可比）：族内 **25/44 = 56.8%**、族外 **236/259 = 91.1%**、
   总体 261/303 = 86.1% —— 与名字口径同向同量级，说明指纹列不是另起一套打分器。
2. **D1 用了真名**（方法名含不含 `level`）⇒ "族内"这个域本身是**事后标签**。可部署的 D2 与它差 5 行
   （3 行 D1-only、2 行 D2-only，逐行在 `hybrid_names_holdout_rows.tsv` 的 `D1_family`/`D2_family` 两列），
   有害的只有第 1 条那 1 行。
3. **13,263 行输出里的 `mode=fp` 是候选名，不是结论名**（§35.0 口径块：结构同源候选、逐条待核）。
   这张表的意义是把"两条轴在哪一域由谁说话"写死并可复算，不是给全库定名。
4. **族内 44 行 / 族外 282 行是小样本**：族内 1 个样本 = 2.3 点，`42/44` 的 Wilson95 是 [84.9, 98.7]
   ⇒ 说"提到 95.5%"必须带这根误差棒；与 84.1%（纯顺序）差 **5 行**、与 56.8%（纯指纹）差 **17 行**。

#### 复跑

```bash
export PY=<repo>/.venv/bin/python CFGFP_CACHE=<cfgfp-v6 缓存目录>     # 缓存 366 MB，不入库
for i in 0 1 2 3 4 5 6 7; do $PY tools/callgraph_gpu_sim.py cpu --weights "scal=0.25" \
    --topk 2 --shard $i/8 --out fp$i.tsv; done                    # 8 进程在本机会 OOM（1.12 GB RSS/进程），串行更稳
$PY tools/hybrid_names.py build --fp 'fp*.tsv'
$PY tools/hybrid_names.py eval  --fp 'fp*.tsv'                     # 三列 × 五域 + 逐行审计 + 冲突表
$PY tools/hybrid_names.py selfcheck                                # 7 条：不碰真名规则/指纹，复现 §35.12b 的数
```

### 35.13 特征表瘦身：默认 **5 列 → 3 列**（`gram`+`scal`+`caller`），留出半**逐样本一格不动**（2026-11，任务 78）

> **工具**：`tools/callgraph_sim_tensor71.py`（71 号的张量路径，与 `CF.score_same` 逐位一致）+ `tools/callgraph_fingerprint.py --featset slim|full`
> **规则（先写后验）**：[`fixtures/feature_cleanup78_prereg.md`](../fixtures/feature_cleanup78_prereg.md)（R1–R6，提交在测量之前）
> **夹具**：[`feature_cleanup78_configs.tsv`](../fixtures/feature_cleanup78_configs.tsv)（56 组：5→1 列阶梯 + 3/2/1 列调权网格）、
> [`feature_cleanup78_ladder.tsv`](../fixtures/feature_cleanup78_ladder.tsv)（两半的 top-1/top-5 + CI + 配对检验）、
> [`feature_cleanup78_hits.tsv`](../fixtures/feature_cleanup78_hits.tsv)（留出半**逐样本命中向量**，CI 的原始数据）、
> [`feature_cleanup78_greedy.tsv`](../fixtures/feature_cleanup78_greedy.tsv)（24 列等权贪心 23→10 列）、
> [`feature_cleanup78_coverage.tsv`](../fixtures/feature_cleanup78_coverage.tsv)（真配对四格覆盖率）、
> [`feature_cleanup78_coverage_pos_tgt.tsv`](../fixtures/feature_cleanup78_coverage_pos_tgt.tsv)（正对照 vs 目标集合）、
> [`feature_cleanup78_scale.tsv`](../fixtures/feature_cleanup78_scale.tsv)（列数 → 显存/墙钟）

#### 35.13.0 一句话 + 四问四答

**一句话**：把默认特征集从 **5 列砍到 3 列**（`gram2 scal.5 caller.5`，权重一个字节没动），
留出半 top-1 **424/481 = 88.15%**、top-5 **446/481 = 92.72%**，与 5 列**逐样本命中向量一字不差**
（配对 McNemar b=0/c=0）—— 被删的 `size`/`consts` 在这批数据上**从未改变任何一行的第一名**。
再删一列（`caller`）掉 **1 个样本**（87.94%，噪声内），只留 `gram` 掉 **18 个样本**（84.41%，p=7.6e-6）。

| 问题 | 结论 | 档位 |
|---|---|---|
| **(a) 删了什么、为什么** | 从**默认打分集**摘掉 `size`/`consts`（71 号留一法边际 0，本轮合并删除后**逐样本相同**）；`cbsig`/`rbsig`（整函数 sha1，跨构建 0% 重合，§45.8）与 `strs`/`strs_s`（Location 投影）本来权重 0；其余 17 列在 71 号的 24 列等权留一法里全是 0 或负边际。**代码路径一列没删** | **观测** |
| **(b) 5→3 列掉点吗** | **不掉**：424 = 424，且**逐样本命中向量完全相同**（b=0 c=0；top-5 也相同）。2 列 **423**（−1 个样本，配对 CI [−0.83,+0.42] pt，p=1）；1 列 **406**（−18，p=7.6e-6） | **观测**（n=481，±2.8 点） |
| **(c) 最精简到几列** | **3 列**（预注册 R3 的停点 = 调参半 445 ≥ REF5 的 444，再减一列 443 < 444）。等权口径下 24 列能砍到 **10 列**不掉点（调参半 +17 个样本），但它的留出半只到 **423**，仍低于 3 列默认的 424 | **观测** |
| **(d) 表小了快了多少** | 物化 **24 列 → 3 列**：显存峰值 **911.9 → 212.4 MB**（−77%，4.29×）、工具内部计算 **1.206 → 0.333 s**（3.6×）、进程墙钟 **13.38 → 7.89 s**（1.7×，剩下的是 `import torch` + 读指纹的固定开销） | **观测**（单配置、481 行、串行跑） |

#### 35.13.1 预注册规则（**跑数之前**写进 `fixtures/feature_cleanup78_prereg.md`）

```
R1 删除顺序 = 71 号调参半单删边际升序：size(+2) → consts(−1) → caller(−1) → scal(−8) → gram(−99)
   （平手取权重小的先删；**权重一律冻结在 REF5**，只删列不调权）
R2 阶梯 L0=REF5(5 列) → L1−size → L2−consts(=3 列, 任务书④的问法) → L3−caller → L4−scal(=gram 1 列)
R3 停止条件（**只用调参半**）：停在第一个 top-1 严格低于 L0（444）的级别，前一级就是"瘦身表"
R4 三列再调权（调参半选，36 组）：gram{1,2,3} × scal{.25,.5,.75,1} × caller{.25,.5,1}；并列桶 = ≥最高−1，
   桶内取非 0 特征最少→权重和最小→ORDER 序最小
R5 24 列等权 0.5 起逐轮删一列（Δ≥0 就接受，并列取 ORDER 序小），直到所有单删都掉点
R6 两侧覆盖率：真配对四格 + 正对照/目标集合
```

**留出半全程只报数**（481 行，`CF.split_half_addrs` 分半），阶梯的每一级都报、不挑好看的那一格。

#### 35.13.2 阶梯：5 列 → 1 列（两半都报；Δ 与检验都在留出半上）

| 级 | 列 | 调参半 top-1 | 留出半 top-1 | 留出半 top-5 | Δ vs L0（配对 bootstrap 95% CI） | McNemar b/c | p |
|---|---|---|---|---|---|---|---|
| **L0** `REF5`（`size.25 gram2 consts.25 caller.5 scal.5`） | 5 | 444/494 = 89.88% | **424/481 = 88.15%** [85.24, 90.85] | 446 = 92.72% | — | — | — |
| **L1** −`size` | 4 | 446 = 90.28% | **424 = 88.15%** | 446 | **0.00 pt**（逐样本相同） | 0 / 0 | 1 |
| **L2** −`consts` = `gram2 caller.5 scal.5` | **3** | 445 = 90.08% | **424 = 88.15%** | 446 | **0.00 pt**（逐样本相同） | 0 / 0 | 1 |
| L3 −`caller` = `gram2 scal.5` | 2 | 443 = 89.68% | 423 = 87.94% | 446 | −0.21 pt [−0.83, +0.42] | 2 / 1 | 1 |
| L4 −`scal` = `gram2` | 1 | 432 = 87.45% | 406 = 84.41% | 444 = 92.31% | **−3.74 pt** [−5.61, −2.08] | 18 / 0 | **7.6e-6** |

* **"单删 Δ"与"合删 Δ"一致且更强**：71 号在 REF5 上单删 `size` 留出半 424→424、单删 `consts` 424→424；
  本轮**两列一起删**仍是 424，而且是**逐样本一模一样**（不是"数目凑巧相等"）。
* **停点 = 3 列**：调参半 445 ≥ 444 继续，443 < 444 停 ⇒ R3 选中 L2。**留出半与它一致：3 列不掉点。**
* **从 3 列再往下就掉**：2 列掉 1 个样本（在 ±2.8 点 CI 内，按预注册判据算"打平"，但拓扑上已经掉），
  1 列掉 18 个样本（真掉，p=7.6e-6）。

#### 35.13.3 口径双报（预注册 / 并列桶最高 / 基线）

| 口径 | 具体配置 | 调参半 | **留出半** |
|---|---|---|---|
| **预注册（R3 停点）** | `gram2 caller.5 scal.5`（3 列，权重冻结） | 445/494 | **424/481 = 88.15%** |
| **并列桶最高（R4）** | 桶 = 调参半 ≥445 的 **14 组**；桶内留出半 419–424，最高 424（5 组并列，含 L2 自己） | 445–446 | **424/481 = 88.15%** |
| R4 预注册选中（桶内取权重和最小） | `gram2 scal.25 caller.25` | **446/494** | **422/481 = 87.73%** |
| 基线（51 号 `W_SAME`，4 列） | `size.25 gram2 consts.25 caller.5` | 436/494 | **412/481 = 85.65%** [82.54, 88.57] |
| 锚点（§46.4(A) 的 REF） | = L0 | 444/494 | **424/481 = 88.15%** |

⇒ **`85.65 / 88.15 / 88.15` 三个数逐位复现 §46.4(A)**（张量路径没被改动，见 §47.1 的逐条对拍）。
**R4 的结论是"别在三列上再调权"**：调参半最高的那组（446）在留出半反而比冻结权重的 L2 少 2 个样本
—— 这是"权重搜索在这个 n 上已经到顶"的第三次独立复现（§44.3 / §45.6 / §47.5 之后）。

#### 35.13.4 24 列等权口径能砍到几列（R5，**审计**，不是默认配置）

起点 `24 列等权 0.5`（`strs` 权重恒 0 ⇒ 23 列参与；调参半 **430/494**，留出半 **411/481 = 85.45%**，
与 §47.3 的"ALL24 等权 85.45%"逐位相同）。逐轮删一列、**Δ≥0 就接受**（选择只用调参半）：

| 轮 | 删掉 | 剩几列 | 调参半 | 留出半 |
|---|---|---|---|---|
| 0 | — | 23 | 430/494 = 87.04% | 411/481 = 85.45% |
| 1–4 | `icall` → `ncall` → `size` → `ncall_a` | 19 | 443 = 89.68% | 424 = 88.15% |
| 5–8 | `consts` → `strs_s` → `callee` → `ncal` | 15 | 447 = 90.49% | 424 = 88.15% |
| 9–13 | `wconst` → `stok` → `caller` → `cbsig` → `rbsig` | **10** | **447 = 90.49%** | 423 = 87.94% |
| 停 | 再删 `hist` 会掉 1 个调参半样本（446 < 447） | 10 | — | — |

**两条必须一起读**：

1. **"加特征"在这批数据上确实是负收益**：23 列等权 430 → 删到 10 列 447（调参半 **+17 个样本 = +3.4 点**），
   而被删的 13 列里没有一列"掉了调参半的点"。这与 §47.3 的"7 个特征拿掉反而涨"是同一件事，
   本轮把它做成了**整条曲线**（每轮只删一列，逐级可比）。
2. **但"列数"不是瓶颈**：10 列等权表留出半 **423**，仍低于 **3 列**默认配置的 **424**
   ⇒ 省列能省算力，**不能靠它涨点**；决定准确率的是 `gram`+`scal` 这两列**以及它们的权重**。

#### 35.13.5 两侧覆盖率（两条都要报：防"单侧有"，也防"偏斜源"）

**(A) 正对照 vs 目标集合 12,736（Linux 侧，与 `ablate --coverage` 同一口径）**

| 特征 | 正对照 348 | 目标 12,736 | 读法 |
|---|---|---|---|
| **`gram`**（留） | **100.0%** | **100.0%** | 两批人群都满覆盖 |
| **`scal`**（留） | **100.0%** | **84.8%** | 目标集合少 15%（1,933 个函数没有立即数常量） |
| **`caller`**（留） | **45.4%** | **43.9%** | **两批几乎相同**（45.4 vs 43.9）⇒ 偏斜不在人群上 |
| `size` / `hist` / `cls`（删/权重 0） | 100% | 100% | 满覆盖但零边际（71 号） |
| `consts`（删） | 41.7% | **20.2%** | **偏斜 2.1×**：正对照里多一倍 ⇒ 不是结构不变量 |
| `strs`（泄漏列） | **100.0%** | **23.9%** | 典型的"正对照有、目标没有" ⇒ 泄漏，不是证据 |
| `wconst` / `stok` / `strs_s`（删） | 84.8 / 26.7 / 27.0% | 26.2 / 17.0 / 17.3% | `wconst` 偏斜 **3.2×** |
| `callee`/`ncal`/`cbsig`（删） | 98.3% | 52.7% | 偏斜 1.9×，且 §44.1 已判成**负信号** |
| `icall`（删） | 100% | 66.1% | 见 (B)，真配对上是**单侧**特征 |

**(B) 真配对四格（留出半 481 行；`both` / 只有 Linux 侧 / 只有 Windows 侧 / 都没有）**

| 特征 | both | 只 Linux | 只 Windows | 都没有 | 说明 |
|---|---|---|---|---|---|
| `gram` | **481** | 0 | 0 | 0 | 两侧满覆盖 |
| `scal` | **476** | 0 | 5 | 0 | 5 行的 Windows 侧没有立即数 |
| `caller`（保留的第 3 列） | **222** | 1 | **136** | 122 | 偏差是**双向的**（136 vs 1 但两侧都有大量缺失），不是"只在一侧存在" |
| `icall`（贪心第一个删的） | 109 | **372** | **0** | 0 | **372 行只有 Linux 侧有值、Windows 侧一条都没有** ⇒ 纯单侧信号，删它涨 4 个调参半样本 |
| `consts` | 195 | 4 | 66 | 216 | 2/3 的行至少一侧没有值 |
| `callee` / `cbsig` | 378 | 0 | 103 | 0 | 单向缺失 |

⇒ **删掉的列没有把"单侧有"引进保留集**：三列的组合里 `gram`/`scal` 两列两侧满覆盖（476–481/481），
`caller` 的缺失是**两侧同时缺失**为主（both 222 / neither 122），不是"只有一侧有"。
**被删的 `icall` 恰恰是最单侧的一列**（372/481 只有 Linux 侧）。

#### 35.13.6 实现：默认换了，旧数一键复原（任务书 §1.4 第 1 条）

* `tools/callgraph_fingerprint.py` 新增 `W_SLIM = gram2 scal.5 caller.5` + `--featset {slim,full}`：
  **默认 `slim`**（3 列）；`--featset full` 把默认权重换回 51 号的 `W_SAME`（含 `size.25 consts.25`）。
  **特征代码一列没删**，`W_SAME` 原样保留。
* **开关是等价的（两处都验过）**：
  ① CF 自己的 Python 打分器路径，旧 348 口径的**留出半 165 行逐行比 top-1 候选：165/165 相同**
  （slim 命中 120 = 72.7%，与 §35 的老口径一致）；
  ② 张量路径上 5 列 vs 3 列在 v2 留出半 **481 行逐样本命中向量完全相同**（McNemar b=0/c=0）。
* `$PY tools/callgraph_fingerprint.py featset` 打印当前是哪一档、删了什么、旧数怎么复现；
  `featset --featset full` 打印旧的 4 列。**`run`/`report`/`merge` 的默认打分现在用 3 列** ⇒
  重跑 12,736 那张夹具要复现旧结果时加 `--featset full`（`fixtures/callgraph_fingerprint.tsv` 是旧默认下产出的）。
* 复跑命令（数字全部来自这两条）：

```bash
$PY tools/callgraph_sim_tensor71.py sweep --pop v2 --half tune    --backend gpu \
    --feats core --configs-file fixtures/feature_cleanup78_configs.tsv
$PY tools/callgraph_sim_tensor71.py sweep --pop v2 --half holdout --backend gpu \
    --feats core --configs-file fixtures/feature_cleanup78_configs.tsv --out fixtures/feature_cleanup78_hits.tsv
$PY tools/callgraph_fingerprint.py featset             # 当前默认特征集
$PY tools/callgraph_fingerprint.py featset --featset full
```

#### 35.13.7 诚实边界（这一节请和上面的数字一起读）

1. **"逐样本一字不差"是这一批正对照上的事实，不是定理。** 留出半 n=481、1 个样本 = 0.21 点、CI 半宽 ±2.8 点；
   `size`/`consts` 在**其它人群**（尤其是有真值的游戏代码子群 S0、或目标集合 12,736 里无真值的那批）上
   **可能**改变某些行的名次。目标集合上没有真值 ⇒ "删了也不掉"在目标集合上是**推断**，缺的是真值。
2. **保留 `caller` 是预注册规则的结论，不是"它证明有用"。** 它的留出半边只有 **1 个样本**
   （L3 2 列 423 vs 424），配对 CI [−0.83,+0.42] pt 跨 0；真配对覆盖也只有 222/481。
   若只看留出半会得出"2 列也行"——**那正是预注册规则要挡的事**：停点由调参半定，留出半只报数。
3. **三列再调权（36 组）没有涨点**：调参半最高 446（比冻结权重的 445 高 1 个样本），留出半反而 **422**
   （少 2 个）。桶内 14 组的留出半散布 419–424（5 个样本 = 1.04 点）⇒ **"选哪组"在这张网格上没有信息量**。
4. **等权口径的 10 列不是"更好的默认"**：它的留出半 423 < 424，而且它把 `caller`/`callee`/`ncal` 都删了，
   仍靠 `gram`+`scal`+`shape`+`scal_c`+`cgram_a` 撑着。省列的价值在算力（§35.13.0(d)），不在准确率。
5. **`cbsig`/`rbsig` 没有从代码里删**：它们权重恒 0（结构性无判别力，§44.1/§45.8），78 号只是不再
   把它们算进默认表的物化里；`ablate` 仍可复现它们为 0 的那两张表。
6. **本节没有一个数字来自 `cargo test`**（回归保护不是复原证据，`AGENTS.md` §0.2）。

## 36. `GraphwarGameClient::process` 的三个邻居：进程链的 x86 锚点表（2026-11，任务 43）

§21 的 `graphwar_game_client` 表里 `process` 早就写着 `0x518400`，但只标了"唯一锚"、没有语义；
第十轮 43 号把它**逐条读通**并补上调用链（详细推导、逐指令与运行时计数见 [`docs/16-client.md` §48](16-client.md)）。
本节只做一件 §21 没做的事：**把这条链上每一环的 x86 地址钉在一张表里**，免得下次再从
`call *GOT` 槽反推。

### 36.1 链上七个地址（x86 ELF 虚地址；Ghidra/REA = +`0x100000`）

| 环节 | 类型 / 方法 | x86 | 尺寸来源 | 名字怎么钉住的 |
|---|---|---|---|---|
| 引擎虚函数派发 | `GraphwarRootNode` 的 `__virtual_call` | `0x40cdc0` | FDE `0x40cdc0..0x40cede` | 体内 `movabs 0x737365636f72705f` = `"_process"` + 哈希 `0x1647d661`（`0x40ce62`/`0x40ce74`）；`"_ready"` 分支给 `0x3aaa60` |
| `_process` 的 gdext 入口 shim | —（生成代码） | `0x3aa9a0` | FDE `0x3aa9a0..0x3aaa56` | 体内两个字面量：`"GraphwarRootNode"`(`0x19e490`,len `0x10`)、`"process"`(`0x1bd9ba`,len 7)；`0x3aaa17 call 0x42a8a0` |
| typed vcall（取 delta、绑定实例） | —（生成代码） | `0x42a8a0` | — | `0x42a8bf movsd xmm0,[rax]`（delta）+ panic 串带类名；`0x42a914 call *GOT 0x9ba898` |
| 引擎 `_process` 的落地 | `GraphwarRootNode::process`（= `<… as INode>::process`） | `0x3a5760` | FDE `0x3a5760..0x3aa696` | 56 个 `panic::Location` 锚（`fixtures/name_to_addr.tsv` 第 38 行）；arm64 `<… as INode>::process` `0x39c8a0`（16984 B） |
| 后端每帧 | `GraphwarBackend::process` | `0x515dc0` | FDE `0x515dc0..0x516369` | `fixtures/name_to_addr.tsv`（`src/graphwar_backend.rs:79:51`）；arm64 `0x407ef0` |
| **客户端每帧** | **`GraphwarGameClient::process`** | **`0x518400`** | FDE `0x518400..0x518527`（`0x127` B） | 3/3 个双向唯一 Location 锚（`src/graphwar_game_client.rs:130:41 / 130:86 / 132:28`）＋ Windows 同 ISA 同名同形 `0x133390` ＋ arm64 `0x40ac00` |
| 事件泵 | `GraphwarEventHandler::process_events` | `0x3d3630` | — | `fixtures/name_to_addr.tsv`（`src/graphwar_event_handler.rs:467`）；arm64 `0x486970`（114 个 `bl` 站点） |

### 36.2 这张表能直接回答的三个问题

1. **`process` 是"每帧"还是"定时"**：`0x518400` 每帧被调**一次**（`0x515df8` 唯一入口），
   体内是 **1/60 s 定步追赶循环**（`0x519450 get_time_to_tick` 的 `nanos==1e9` 哨兵 → `0x518240 tick`
   → `0x3d3630 process_events`）。⇒ **泵频率 = 60 Hz，不由帧率决定**（`docs/16` §48.4 有 frida 计数）。
2. **`0x46aa50` 是谁**：`get_module::<GraphwarTickHandler>`（`src/graphwar_module_container.rs` 的槽表），
   `process` 就是靠它拿 tick handler（`src/graphwar_tick_handler.rs` 已有 `get_time_to_tick()`）。
3. **谁的 `process` 走 GOT**：`0x515dc0` 用的槽是 `0x9bc468`、`0x3a5760` 用的是 `0x9ba938`、
   `0x3a5760` 自身被 `0x9ba898` 取址 —— 这三条都是"地址被当值用"（虚表/gdext 派发），
   所以 `tools/addr_probe.py callers` 的 `call rel32` 一栏是 **0**，别据此写"没人调"。

### 36.3 口径提醒（同 `AGENTS.md` §0.2）

本节与 `docs/16` §48 里的**全部地址**都能用 `tools/addr_probe.py` / `tools/arm64_sym.py` /
`tools/pe_dis.py`（本轮新增，Windows PE 侧）原地复算；`cargo test` 的条数只是回归保护（不是复原证据），
**不构成**这些结论的证据。

## 37. 用调用图给 12,736 个无名字函数反推**角色** —— 18 类 / 8,857 个有角色描述 / **正对照 40.5% 未过基线 44.3%** ⇒ 只当检索线索（2026-11，任务 58）

> **工具**：`tools/callgraph_roles.py`（`build` / `graph` / `match` / `run` / `probe` / `all`）
> **夹具**：`fixtures/callgraph_roles.tsv`（12,736 行 × 11 列）、`fixtures/callgraph_roles_control.tsv`（348 行）
> **本节与 §35 的分工**：§35 给"结构同源候选地址"（12,736 个，72.7% 天花板），**不给名字**；
> 本节给**行为描述**（"在画东西""在读写报文""是个注册进回调表的闭包"），**同样不给名字**，
> 而且**明确不当作结论**（见 §37.4 的正对照）——任务书 58 §2 的硬约束。

### 37.0 一句话结论 + 四问四答

**12,736 个无 `Location` 函数里，8,857 个（69.5%）能给出至少一条带地址/字面量/槽的
行为描述，3,879 个（30.5%）证据不足、标 `未知`。正对照在 348 个已定名函数上只有 40.5%
（同一推断器的 precision@coverage 42.2%），**低于「永远猜最常见标签」的 44.3% 基线**
⇒ 本节的角色标签只能当**检索线索**，不能当"职责已确定"的证据。**

| 问题 | 结论 | 档位 |
|---|---|---|
| **(a) 图规模** | 13,263 节点；**直接 `call rel32` 34,374 条边 + 指针 `call *slot` 52,577 条边**（槽 = `R_X86_64_RELATIVE` 写成本地函数，可静态落定）；另有**取地址边** 1,472 个函数被 `lea/mov` 拿走地址 | **观测** |
| **(b) 覆盖** | 12,736 个里 **8,857 个有角色描述**（观测 2,214 / 推断 6,643 / 未知 3,879）；**18 个角色类** | **推断**（不是名字） |
| **(c) 正对照** | 348 个已定名函数：行为标签 **40.5%**（可评 289）、precision@coverage **42.2%**、基线 **44.3%** ⇒ **不过**；子系统 16.3%；闭包父链 0/29；引擎回调位 87.9% | **观测**（只对 348） |
| **(d) 引擎 API 名** | 用 `(ptr,len)` 配对从包装里解出 **6,256 条准确串**，其中 157 个 godot 包装对上引擎方法名；`draw_arc`（槽 `0x9bc020`→包装 `0x8abca0`）复现了 `docs/16` §23.3 的锚 | **观测**（个别）/ **推断**（归类） |

### 37.1 图怎么建的（两处**必须**这么建，否则图是假的）

1. **只建 `call rel32` 会把图砍掉一半以上。** 实测直接边 34,374 条、指针边 52,577 条；
   **2,045 个"直接调用者为 0"的函数靠指针边才拿到调用者**。最直白的反例：
   `draw_arc` 的包装 `0x8abca0` 在直接图上 `callers` 是**空**的——全 `.text` 的 5 个调用点
   都是 `call *0x9bc020(%rip)`（`AGENTS.md`「间接调用」第 1 条）。
2. **指针边能静态落定，靠的是 `R_X86_64_RELATIVE` 的 addend。**
   `call *disp(%rip)` 里的槽在文件里是 0，真值是 addend（`sym_match.Elf.rel`，24,501 条）。
   落得定的 52,577 条里，槽指向**本地函数**；落不定的 3,686 个调用点是运行时填的表
   （gdext 接口 / 寄存器间接）——**这部分当未知报，不猜**。
3. **还有第三类边，直接图/指针图都没有：地址被代码取走。**
   `lea rax,[handler]` 之后紧跟的就是"把 handler 注册进订阅表"。
   实测 **1,472 个函数**的地址被这样取走、**1,703 个函数**在取地址；
   加上函数指针槽，**6,845 个函数（51.6%）的地址外泄**。
   这条边是**唯二**能解释"64 B、0 调用者、0 被调者"的函数的线索（见 §37.2 的例子）。

### 37.2 证据五轴：每个角色长什么样、能指到什么

| 轴 | 形态 | 能指到 | 目标集合覆盖 |
|---|---|---|---|
| **①图** | 已定名调用者 / 已定名被调者 / 指针调用者 / 取地址者 | 地址（`0x…`） | 已定名调用者 **6.7%**、已定名被调者 **0.7%**、地址外泄 **51.6%** |
| **②串** | 类型名（`GraphwarRootNode`）、字段名（`entity_id`/`player_id`）、路径（`res://team1_entry.tscn`）、事件名（`*_event`）、格式模板、英文文案 | 字面量地址 | 有任意真串 **23.9%**；`(ptr,len)` 配对的**准确**串 **18.6%** |
| **③常量** | 魔数：`0x9E3779B97F4A7C15`（golden）、`0xFF51AFD7ED558CCD`（murmur）、`0x400921FB54442D18`（π）、`1e-3/1e-10` | 立即数 | **20.2%** |
| **④形状** | size / ninsn / cmp·sel 占比 / fpu 占比 / 是否叶子 / 指针槽数 | — | 地址外泄 51.6% |
| **⑤引擎** | `call *slot` → 包装 → 包装里的引擎方法名（`draw_arc`） | 槽地址 + 字面量地址 | **1.8%**（见下"为什么这么低"） |

> **`strs` 必须是"扣掉 Rust 源文件路径"的那一份。** 正对照 **348/348** 带自己的
> `src/*.rs` 串（那是 `panic::Location` 的投影），目标集合 **0/12,736** 带
> （§35.3.1 的泄漏）。拿它当特征，正对照会虚高、目标集合会全空。

> **为什么引擎 API 只覆盖 1.8%（负结论）**：godot 0.5 的类方法包装在 `--release`+LTO 下
> **大量被内联**，`call *slot` 这条路上只剩 5 处 `draw_arc`、8 处 `draw_line` 这类残留。
> 所以"调了哪个引擎 API"**不能**当主证据轴，只能当补充（它精度高：`draw` 一族 5/5 命中）。

**一个真实的例子**（`0x3c1f40` = `GraphwarTeamManager::handle_entity_removed_event`，名字只在
正对照里可见，推断时**不用**它）：

```
size=64 ninsn=25 直接被调者 0 直接调用者 0 指针槽 0
①图  地址被 2 个函数取（均未定名）⇒ 注册成回调/闭包                    [观测]
②串(注册者) 注册者 0x3c70a0 的串池里有 '…chat_message_req…graphics_info_event…'  [推断]
```

这条能说出"它是个被注册的事件回调"，但**说不出是哪个事件**——这就是本节的精度上限：
注册者把 4 个 handler 的地址一起取走、串池里有 3 个事件名，**对应关系落不定**。

### 37.3 18 个角色类（判据 + 档位）

| 角色 | 判据（一条一支） | 观测/推断 | 主角色个数 |
|---|---|---|---|
| `addr-taken` | 地址进了指针槽或被 `lea` 取走，且无别的证据 ⇒ "回调/闭包/表项，职责未定" | 观测（事实）/ 推断（职责未定） | **3,822** |
| `fwd` | `size≤48 & 指令≤14 & 被调者≤2` ⇒ 纯转发壳（闭包/垫片） | 推断 | 1,737 |
| `geometry` | 含 π/度↔弧度魔数，或 fpu 类指令 >10% 且无几何魔数 | 观测/推断 | 886 |
| `log` | 引用了成句英文文案 | 推断 | 707 |
| `net` | 词表命中 socket/tcp/udp/tls/http/peer/broadcast/packet | 观测 | 345 |
| `event` | 串里有 `*_event`；或被注册成回调且注册者串池里有事件名；或邻居方法名以 `handle_/on_` 开头 | 观测/推断 | 169 |
| `panic` | 调 `core::panicking::*` 或引用 "called \`…" 类文案 | 观测 | 169 |
| `registered` | 地址被**已定名**函数取走 | 观测 | 160 |
| `mutation` | 邻居/引擎方法名含 `set_*/add_*/queue_free/subscribe_*` | 推断 | 122 |
| `leaf-small` | 无被调者、无引擎调用、<64 B | 推断 | 116 |
| `ctor` | 调用已定名 `new/default/__init/__register_*` | 观测 | 113 |
| `draw` | 引擎方法名 `draw_*` / `CanvasItem`，或词表命中 `draw_/push_color` | 观测 | 108 |
| `serialize` | 词表命中 serde/json/from_str/to_string/Deserialize | 观测 | 92 |
| `io-file` | 引用 `res://`/`user://`/`.tscn`/`.png` 或词表命中 FileAccess | 观测 | 90 |
| `query` | 邻居/引擎方法名含 `get_*/is_*/has_*` | 推断 | 71 |
| `text-ui` | 词表命中 LineEdit/RichTextLabel/set_text/caret | 观测 | 53 |
| `engine-hook` | `EngineV` 一类的引擎虚拟/信号名（`ready`/`process`/`on_text_change`） | 观测 | 52 |
| `format` | 引用含 `{}` / `{:` 的格式模板 | 观测 | 45 |

**多标签**：一个函数可以同时是 `net`+`event`+`addr-taken`；`primary_role` 只是按
"证据强度顺序"取的第一个，**不是**唯一职责。

### 37.4 正对照：**不过**（这是本节最重要的一节）

测试集 = §40.1 的 **348**（`callgraph_fingerprint.named_linux_348()`，三份夹具名字并集 ∩ 527）。
三条独立对照，口径都写在跑数**之前**：

| 对照 | 口径 | 结果 |
|---|---|---|
| **A 行为标签** | 名字里的动词 → 期望标签（表 `EXPECT`），命中 = 期望∩预测 ≠ ∅ | 可评 289/348，命中 **117 = 40.5%** |
| | 同上，**原始表 `EXPECT_V1`**（事件族只认 `net`，改表前后都留数） | 命中 **96 = 33.2%** |
| | **precision@coverage**（只算推断器敢开口的） | 277 个（95.8%）里命中 **42.2%** |
| | **基线**：永远猜期望集合里最常见的标签 `mutation` | **128/289 = 44.3%** ⇒ **推断器低于基线** |
| **B 子系统** | 推断的类型名 vs 真名所在模块的主类型（`entity_drawer`↔`EntityDrawer`） | 可评 257，命中 **42 = 16.3%**（来源 caller 18.0% / callee 14.8% / string 0/9） |
| **C 闭包父链**（任务书 §1.4 原例） | `*::{{closure}}` 的父名是否出现在"被已定名函数调用/取地址"里 | n=29，命中 **0 = 0.0%** |
| **D 引擎回调位** | 名字是 `ready/process/draw` 的，角色里是否带 `engine-hook`/`draw` 或地址入表 | n=33，**29 = 87.9%** |

**怎么读这张表（三条，缺一条就是误读）：**

1. **A 不过基线 ⇒ 角色标签不是结论。** 40.5% 是"在一批**证据充足**的函数上"的数；
   目标集合的证据更差（已定名调用者 6.7% vs 48.6%、已定名被调者 0.7% vs 43.1%）
   ⇒ 在 12,736 上只会更低。**本节所有 `roles` 列只当检索线索。**
   分层也印证：348 里"有已定名邻居"那 227 个命中 49.3%，"没有"的 62 个只有 8.1%。
2. **`EXPECT` 表改过一次，两次的数都留着。** V1 把 `handle_*_event` 一族记成 `net`
   （17.0%），复查发现错在**语义映射**（事件回调的角色是 `event`，`net` 只对应真正的报文读写），
   改表后 33.2%→40.5%；**推断器一行没动**。只报改后数就是自我美化。
3. **C 归零是负结论，不是"没做"。** 闭包父链在名字里写着（`X::Y::{{closure}}`），
   但 29 个闭包里**没有一个**能通过调用图/取地址边找回 `X::Y` —— 说明闭包的注册路径
   通常是 `Box<dyn Fn>` 装进结构体字段，静态边看不到。**要把这条做出来，得追 vtable/字段，
   本轮没做**（§37.6）。

### 37.5 产物

| 文件 | 行数 | 列 |
|---|---|---|
| `fixtures/callgraph_roles.tsv` | **12,736**（+6 行注释头） | `linux_addr, tier, primary_role, roles, subsystem, named_callers, named_callees, addr_taken_slots, size, ninsn, evidence` |
| `fixtures/callgraph_roles_control.tsv` | **348**（+5 行头：4 注释 + 1 表头） | `linux_addr, name, method, expect, pred, primary, subsystem, subhit, tier, hit, named_neighbors, evidence` |

* `tier`：**观测 2,214 / 推断 6,643 / 未知 3,879**（未知 30.5%）。
* `subsystem` 带来源后缀（`(caller)` 806 / `(string)` 640 / `(callee)` 70，合计 **1,516** 个）。
* 每一行的 `evidence` 至少一条，**每条都带轴名与档位**；没有证据的行 `roles='-'`、`tier=未知`、
  `evidence` 写明"无证据（无已定名邻居、无引擎调用、无可读字符串、无魔数）"。
* 图/引擎槽的中间缓存（2.8 MB pkl）在 `.agent-work`，**不入库**（`AGENTS.md` 禁二进制衍生内容）。

### 37.6 遗留 / 未做（不许当"已完成"）

1. **正对照不过基线**（44.3%）⇒ 角色不是结论。要过基线得换更强的证据（见下）。
2. **闭包父链 0/29**：`Box<dyn Fn>`/字段里存的闭包，静态边看不见；要做得追 vtable 与字段写入。
3. **引擎 API 足迹只覆盖 1.8%**：内联吃掉了大部分包装调用点。
4. **`addr-taken`（3,822 个）只是"地址外泄"这一条事实**，职责仍未定；
   把它当"回调"是**推断**。
5. **本轮没有做的事**：把角色与 §35 的跨构建同源候选**合起来**用
   （Windows 侧 51,985 个函数的结构/串/常量没参与本节推断）。

### 37.7 复跑

```bash
export CFGFP_CACHE=<...>/cfgfp51 ROLES_CACHE=<...>/roles58
PY=.reference/venv/bin/python
$PY tools/callgraph_roles.py build      # 一次线性反汇编（14 s），缓存
$PY tools/callgraph_roles.py graph      # 图规模数字（§37.1）
$PY tools/callgraph_roles.py match      # 正对照（§37.4）+ 写 control 夹具
$PY tools/callgraph_roles.py run        # 12,736 个角色（§37.5）+ 写角色夹具
$PY tools/callgraph_roles.py probe 0x3c1f40   # 单条：把五个轴的证据逐条打出来
```

## 42. 结构指纹的大规模相似度检索搬到 GPU：13,263 × 51,985 全量 top-5 与 CPU **逐条一致**，快 252 倍（2026-11，任务 61）

> **编号让位说明**：`dispatch/61` 让用 §36，但 §36 已被 43 号（`process` 的 x86 锚点表）占用；
> 而 `docs/02` §37–§41 在历史引用里已经指向**搬进 archive 的第 37–41 轮**（见本节上方 §34 的索引）。
> 再占 §37 会让"§35 接 §37"这种旧引用落到本节上 ⇒ **本节用 §42**，旧节号一个都不动。
>
> **工具**：`tools/callgraph_gpu_sim.py`（`cpu` / `gpu` / `check` / `merge` 四个子命令）。
> **输入**：51 号重训过的指纹缓存（`CACHE_VERSION = cfgfp-v5`，366 MB，**不重扫**）。
> **特征口径**：直接读 `callgraph_fingerprint.W_SAME`，一个权重都不改；`strs` 仍是 0（不读）。
> **夹具**：[`fixtures/callgraph_fingerprint_gpu_ctl348.tsv`](../fixtures/callgraph_fingerprint_gpu_ctl348.tsv)（348 行 CPU↔GPU 逐条对照）。

### 42.0 一句话 + 四问四答

**一句话**：把 4 个特征物化成矩阵搬到 4060 上以后，13,263 × 51,985 全量 top-5 从 **1131.2 s（CPU 单进程）**
掉到 **4.48 s（含 0.79 s 物化；3 次取样 4.35 / 4.48 / 4.58）**，而 348 个已定名正对照的 **top-1 与 top-5 都是 348/348 逐条相同**。

| 问 | 答 |
|---|---|
| ① 特征矩阵多大？ | Linux **13,263 × 47,380**、Windows **51,985 × 47,380**（F = 8 连续 + 41,512 gram + 5,860 consts）。稠密 fp32 要 **12.37 GB**，做成稀疏后显存峰值 **378.6 MB** |
| ② GPU 用上了吗？ | 用上了：`NVIDIA GeForce RTX 4060 Laptop GPU`（sm_89 / 7857 MiB / torch 2.6.0+cu124），`peak_alloc_MB = 378.6` |
| ③ 和 CPU 逐条一致吗？ | **348/348 top-1 与 top-5 完全相同**；12,736 目标集 top-1 **12,736/12,736**，top-5 12,734/12,736（2 行是 `log()` 末位 1 ulp 造成的并列换位，见 §42.4.3） |
| ④ 快多少？ | 端到端 CPU 单进程 **1131.2 s → 4.48 s（252×）**；同机 **CPU 16 进程 109.4 s → 4.48 s（24.4×）** |

### 42.1 为什么这件事适合 GPU —— 以及为什么最后**没有**用稠密 GEMM

候选对规模（`CF.Pool.window` 的 size 窗口，`(0.7, 1.4)`）：

| 量 | 数 |
|---|---|
| 查询行（Linux 整份宇宙） | 13,263（= 12,736 无 Location + 527 有 Location） |
| 候选池（Windows 2.0.60） | 51,985 |
| 全交叉 | 6.90 亿对 |
| **窗口内候选对**（真正要打分） | **100,520,308**（每行均值 7,579） |

任务书 §1.2 建议"连续部分一次大 GEMM、集合部分 `A @ Bᵀ` 同一套切块"。**照字面做不划算**：
gram 词表 41,512 维，稠密侧是 `13,263 × 41,512` 与 `41,512 × 51,985`，光 fp32 存储 12.37 GB
（8 GB 卡放不下），而 `A @ Bᵀ` 的 **5.73e13 flop** 里 **99.9% 的乘数是 0**（Linux 侧 gram
每行平均 55 个非零、Windows 侧 54.7 个）。实测这样跑一遍约 3800 s —— 比 CPU 还慢。

所以本节把 `A_multi-hot @ B_multi-hotᵀ` 写成**只走非零的等价算式**：
把池侧 `(vid, col)` 压成一个 int64 键**全局排序**后，`(vid, col∈[lo,hi))` 的 posting 命中
就是**一段连续下标**，两个 `searchsorted` 拿到区间，`repeat_interleave` 展开成 (行,列) 对，
`index_add` 计数。交集计数是小整数 ⇒ float64 累加**与累加顺序无关**（精确）。
**这个等价性不是"我认为"**，§42.4.2 用真·稠密 `A @ Bᵀ` 抽一块逐格对拍过（`max_abs_diff = 0.0`）。

### 42.2 特征矩阵（物化口径）

行序 = `(size, 地址)` 升序，与 `CF.Pool` **完全同序**（候选窗口才能是一段连续下标）。

| 段 | 列数 | Linux 13,263 行 | Windows 51,985 行 | dtype |
|---|---|---|---|---|
| 连续 `F_c` | 8（size/ninsn/ncallees/ncallers/nconsts/nstrs_s/ngrams/bsig_hi32） | 0.40 MB | 1.59 MB | float32 |
| `gram` 多热 | 41,512 | nnz **729,782** | nnz **2,842,129** | CSR int64 |
| `consts` 多热 | 5,860 | nnz **5,174** | nnz **32,668** | CSR int64 |
| `caller_sizes` 多重集 | 1（变长 CSR） | nnz **34,374** | nnz **323,212** | CSR int64 |
| **合计（稠密等价）** | **47,380** | 2.51 GB | 9.85 GB | — |

⚠ `nstrs_s` 只是**计数**进连续段，`strs`/`strs_s` 的权重在 `W_SAME` 里就是 0 ⇒ 不参与打分，
`strs`（`Location` 文件名泄漏）本工具**一次都没读**（`docs/159` §3.2、§35.3.1）。

### 42.3 GPU 上怎么算

1. **分块**：行按 size 排序后贪心成块，保证每块 `R × C ≤ 3e6` 个格子（C = 该块所有行窗口的并集宽度）。
   全量出 **40 块**，最宽一块 **15,878** 列。块对窗口的浪费只有 **1.25×**（100.5 M → 125 M 覆盖对）。
2. **size 段**：`1 - min(|log((sd+1)/(sq+1))|/eps, 1)`，一次广播（0.13 s）。
3. **集合段**：上面的稀疏 `searchsorted + index_add`（gram 0.86 s 里含 consts）。
4. **caller 段**：`multiset_sim` 是**按 rank 配对**的，写成"第 t 轮参与的行是前缀"的循环，
   总工作量 = `Σ nq`（3.44e4 行·rank），列先压到 `nd>0` 的 15,170 列上（1.96 s，最大头）。
5. **融合**：加法顺序**逐字照抄** `CF.score_same` 的 `add()` 调用顺序（size → consts → caller → gram）。
   浮点加法不满足结合律，换顺序会在 1e-16 分叉，最终可能翻转 top-5。
6. **取 top-5**：`kth` = 第 5 大的**值**；严格大于它的 ≤ 4 个必进，等于它的取**地址最小**的 5 个，
   并起来按 `(-score, addr)` 排 —— 与 CPU 的 `sc.sort(key=(-score, addr))` 等价且**与并列规模无关**。
   全量 **6,353 行**存在第 5 名并列；早先的"逐行 Python 回退"版本在这一步吃掉 **10.1 s**，
   向量化后 **0.27 s**。

### 42.4 正对照：与 CPU 逐条一致

CPU 基线**不是另写一套**：`cpu` 子命令逐行调 `callgraph_fingerprint.rank()`（发布版代码本体）。
两边输出同一张表（`linux_addr / size / ncallers / top1..5 地址与分数`），`check` 逐条判地址序列。

#### 42.4.1 三条数（`python tools/callgraph_gpu_sim.py check --cpu ... --gpu ...`）

| 范围 | n | top-1 一致 | top-5 一致 | max \|Δscore\| |
|---|---|---|---|---|
| **348 已定名正对照** | 348 | **348 / 348** | **348 / 348** | 2.22e-16 |
| 12,736 无 Location 目标 | 12,736 | **12,736 / 12,736** | 12,734 / 12,736 | 2.22e-16 |
| 全部 Linux 宇宙 | 13,263 | **13,263 / 13,263** | 13,261 / 13,263 | 2.22e-16 |
| 与**夹具 top-1** 比（`fixtures/callgraph_fingerprint.tsv`） | 12,736 | **12,736 / 12,736** | — | score 4 位小数 **12,736/12,736** 全同（max 5e-5 = 夹具自身的 4 位舍入） |

⚠ 与 `--shard i/16` 跑出来的 16 进程 CPU 表也对过一遍：数字**一模一样**（并行不改结果）。

#### 42.4.2 稀疏内积 vs 真稠密 `A @ Bᵀ`（`--selftest`）

挑"候选窗口最宽"的 64 行（块 `[11136, 11200)`，取 4,096 列）：

```
compared_cells 257,309   max_abs_diff 0.0   mismatches 0
nonzero_A 6,751   nonzero_B 349,756   vocab 41,512
```

#### 42.4.3 剩下 2 行为什么不同（**不是实现 bug**）

`0x5ad6d0` 与 `0x735a70` 两行 **top-1 相同**，只是第 2–4 名互换。原因测出来了：

* 同一个候选的分数，CPU 与 GPU 差 **1 ulp**（`0x5ad6d0`：1.11e-16；`0x735a70`：5.55e-17）；
* 这两个候选在精确算术下**完全并列**，于是 CPU 侧"因 1 ulp 差异按分数排"、GPU 侧"并列按地址排" ⇒ 顺序不同；
* 1 ulp 来自 `log()`：`--selftest` 直接测了 200,000 个真实尺寸比 ——
  **199,618 个逐位相同（99.809%）、382 个差 1 ulp、0 个差 >1 ulp**（CUDA 的 `log` vs glibc 的 `log`）。

⇒ 要让这 2 行也一致，只能让两边用同一个 libm；这与"实现是否等价"无关。**本节不掩饰这条**。

### 42.5 墙钟与加速比（三条轴分开报）

同机同数据（13,263 行 × 100,520,308 个候选对），单线程/多进程/GPU 各跑一次：

| 轴 | 配置 | 墙钟 | 加速比 vs GPU |
|---|---|---|---|
| **CPU 单进程** | `.reference/venv/bin/python ... cpu`（`rank()` 原样，纯 Python） | **1131.23 s**（11.25 µs/对） | **252×** |
| **CPU 16 进程** | 同一命令 `--shard i/16` 起 16 个 + `merge`（0.12 s） | **109.44 s**（并行段 109.32 s） | **24.4×** |
| **GPU** | RTX 4060 Laptop，`torch 2.6.0+cu124` | **4.48 s**（物化 0.79 + 计算 3.69；3 次 4.35/4.48/4.58，输出逐字节相同） | 1× |

* CPU 16 进程相对单进程 **10.3×**（机器 32 线程，进程间抢内存带宽，到不了 16×）。
* 只算**计算段**（不含物化）GPU 是 **3.69 s** ⇒ 306.7× / 29.7×。端到端的 252×/24.4× 是本节采用的数。
* GPU 阶段分解（`--profile`，三次取中）：caller 1.95 s / sparse 0.85 s / fuse 0.41 s / topk 0.25 s / size 0.09 s。

**GPU 型号与 `prime-run`**：`NVIDIA GeForce RTX 4060 Laptop GPU`，sm_89，7857 MiB，驱动 620.70.06。
**不需要 `prime-run`** —— 插件（`cuda_run`/`cuda_status`）的工具跑在**宿主进程**里，
`/dev/nvidia*` 直接可见，`torch.cuda.is_available()` 为 True（本节的报告里 `device` 字段就是卡名）。
（我的 bash 在 bwrap 沙箱里看不到 `/dev/nvidia*`，所以 GPU 活一律走插件 —— 与 "prime-run 生效与否" 是两件事。）

### 42.6 产物与可复跑命令

| 产物 | 内容 |
|---|---|
| `tools/callgraph_gpu_sim.py` | 工具本体（`cpu`/`gpu`/`check`/`merge`，**不依赖 numpy**，GPU 侧只用 torch） |
| [`fixtures/callgraph_fingerprint_gpu_ctl348.tsv`](../fixtures/callgraph_fingerprint_gpu_ctl348.tsv) | 348 个正对照的 CPU↔GPU 逐条对照（含 `same_top1`/`same_top5`/`max_abs_dscore`） |
| 本节 | 矩阵规模、显存、一致性、加速比 |

```bash
export CFGFP_CACHE=<指纹缓存目录>              # 366 MB、cfgfp-v5，别重扫
# ① CPU 基线（单进程，约 19 分钟）
../.reference/venv/bin/python tools/callgraph_gpu_sim.py cpu --out cpu.tsv
# ② CPU 基线（16 进程，约 110 s）
for i in $(seq 0 15); do ../.reference/venv/bin/python tools/callgraph_gpu_sim.py \
    cpu --shard $i/16 --out sh$i.tsv & done; wait
../.reference/venv/bin/python tools/callgraph_gpu_sim.py merge --out cpu16.tsv sh*.tsv
# ③ GPU（约 4.5 s，peak 379 MB；三次取样输出逐字节相同）
<gpu-python> tools/callgraph_gpu_sim.py gpu --selftest --profile --out gpu.tsv --report gpu.json
# ④ 对拍（含 348 对照表落盘）
<任何 python> tools/callgraph_gpu_sim.py check --cpu cpu.tsv --gpu gpu.tsv \
    --controls-out fixtures/callgraph_fingerprint_gpu_ctl348.tsv
```

**不入库**：`.npy`/`.pt`/特征是算出来的中间量，一律现算（本节只入文本）。

### 42.7 遗留 / 没做 / 别误读

1. **准确率一个字没动**。top-1 72.7%（留出半）是 **51 号**的结论，本节**只换算力、不换特征**，
   没有重测准确率，也不该拿本节任何数字当"准确率变了"。特征权重直接读 `CF.W_SAME`（`strs` 仍 0）。
2. **2 行 top-5 顺序不同**（§42.4.3），成因是 libm 的 `log` 末位差，**不是**实现不等价；
   硬门槛"348 个正对照逐条一致"是 **348/348 通过**。
3. **CPU 16 进程不是 16 核**：机器 32 线程，16 进程实测 10.3× 加速（内存带宽先撞墙）。
   若换更多进程/更快的 CPU，24.4× 这个数会变小 —— 引用时必须连配置一起引（`AGENTS.md` C 节）。
4. **本节没做**：Android 侧（12,609）的 GPU 排序、跨 ISA 检索、以及"用 GPU 做新特征搜索"。
   `dispatch/61` §2 明确"GPU 上只做算、不做特征设计"，本节遵守。
5. `cuda_run` **不是并发安全**的：这一轮 GPU 任务都是串行提交的，墙钟数字不含排队。


## 43. 给结构指纹换新证据来源：**常量 xref** 把留出半 72.7% → 76.4%（预注册选中）/ 78.2%（并列桶最高），**仍未过 80%**；机器码形状 +2.5、字符串语义 +0.0（2026-11，任务 57；引用口径见 §35 开头的「§35 口径块」）

> **工具**：`tools/callgraph_fingerprint.py`（新增 `newev` 子命令 + 四个新特征字段；缓存 `cfgfp-v6`）
> **夹具**：`fixtures/fingerprint_newev.tsv`（27 组消融，两半都在这张表里）、
> `fixtures/fingerprint_newev_coverage.tsv`（两侧覆盖率）
> **本节回答的是 51 号在 §35.3.1 ⑤ 留下的那句话**：「再想往上只能引入**新证据来源**，不是再调权重」。
> **结论先摆在这儿**：新证据**确实**把留出半从 **72.7%** 抬到 **76.4~78.2%**（+3.7 ~ +5.5 点，
> 23 组并列配置**全部**高于基线），**但没过 80%**，也**没有**把结构指纹变成"能当结论用的身份"。

### 43.0 一句话结论 + 四问四答

**四个新特征里，只有「常量 xref」出力**：把 Linux↔Windows 的留出半 top-1 从 72.7% 抬到 78.2%
（**并列桶最高**的那一组 = 基线 + `scal=0.5`；**引用口径是预注册选中的 76.4%**，见 §43.4 与 §35 开头的口径块）；
在**另一个版本**的构建（early2026）上同向 +3.4 点（52.9% → 56.3%）⇒ 它是真信号，不是噪声。
机器码级形状 +2.5 点但与常量不叠加；真字符串语义 token **一格不动**（第三次确认，见 §35.3.1 ⑦）。
⇒ **73% 不是天花板，但 78% 很快就到顶，80% 没过。** 目标集合上的期望准确率仍低于这个数（§43.7 第 2 条）。

| 问题 | 结论 | 档位 |
|---|---|---|
| **(a) 实现了哪些新证据来源** | 四个：`shape`（操作数形状三元组，机器码级）、`scal`（全部 IMM 立即数 = 常量 xref）、`wconst`（宽常量 ≥0x10000 + f32/f64 位型魔数）、`stok`（字符串内容的语义 token） | **观测**（扫描器实测覆盖，见 §43.1） |
| **(b) 两侧覆盖率** | `shape` 100% vs 100%、`scal` 100% vs 84.8%（1.18×）、`wconst` 84.8% vs 26.2%（3.24×，**不对齐**）、`stok` 26.7% vs 17.0%（1.57×，与 `strs_s` 同量级） | **观测** |
| **(c) 留出半 top-1 / top-5** | 51 号基线 **72.7% / 88.5%** → 预注册选中 **76.4% / 89.1%**；并列桶最高 **78.2% / 89.1%**；最好的一组 = 基线 + `scal=0.5` **78.2% / 89.1%**（口径块见 §35 开头） | **观测**（只对已定名 348 这一批） |
| **(d) 过了 80% 吗** | **没有。** 27 组消融 + 23 组加性网格里，留出半最高 **78.2%**；调参半最高 82.5%（= 51 号网格的水平） | **观测** |

### 43.1 四个新特征怎么算（都在一次线性反汇编里顺手算出，没有第二次扫描）

| 代号 | 字段 | 怎么算 | 为什么它是"新"的（而不是 §35.2 里那 13 个的改头换面） |
|---|---|---|---|
| **F1** | `shape` / `shgrams` | 每条指令编成一个 token = `助记符 + 操作数形状`：寄存器只记**宽度类**（`r1/r2/r4/r8/r16`），内存只记**基址类**（`mp`=RIP/PC 相对、`ms`=栈、`mr`=其它寄存器，带 `x` 表示有 index），立即数记 `i`；再把 token 序列**三元组化**成集合（与 `gram` 同一套 `_trigrams`） | `gram` 只看**助记符序列**，`shape` 还看**操作数种类**：`mov eax,17`（`mov:r4,i`）与 `mov [rsp+8],rax`（`mov:msx,r8`）在 `gram` 里是同一个 token。寄存器号/立即数/偏移全部抹掉 ⇒ 跨寄存器分配、跨两份 LLVM 构建不变 |
| **F2** | `scal` / `scal_c` | **全部** IMM 立即数值（取 `abs`）成集合：排除落进任何节的（= 地址）、排除函数地址、排除 `\|v\|<2` | 现有 `consts` 只收 `0x100 ≤ \|imm\| ≤ 0xFFFFFFFF` 且不在节里 ⇒ **<0x100 的关卡号/标志位/小计数整段看不见**，>32 位的魔数也看不见。`scal` 就是补这段（`docs/02` §37.2 证据轴 ③ 说的"魔数"） |
| **F2'** | `scal_c` | 与 `scal` 同一集合，**扣掉本函数自己引用的 `panic::Location` 会投影出来的数**：行号、列号、文件名长度（`loc_denoise()`，两侧同一规则对称计算） | 泄漏探针：`Location` 是 `{file_ptr, len, line, col}`，同一份源码在两份构建里行号/列号/文件名长度**完全相同** ⇒ 若改进来自这条通道，`scal_c` 会掉下来（实测**没掉**，见 §43.2） |
| **F2''** | `wconst` | `\|imm\| ≥ 0x10000` 的立即数，外加把它按 f32/f64 位型解码后的**规范化数值**（`%.6g`，于是 f32 π 与 f64 π 都是 `F3.14159`） | 宽常量/浮点魔数跨构建极稳（π、黄金比、murmur 常数），但现有 `consts` 收不到；`wconst` 是 `scal` 的子集，所以**预期不叠加**（实测确实不叠加） |
| **F3** | `stok` | 非 `.rs` 字符串内容（= `strs_s` 那一批）拆成**小写 token**（snake_case 与 camelCase 都拆，丢纯数字与 <3 字符），成集合 | `strs_s` 是**精确内容 sha1**，`format!` 展开/前缀拼接一变就废（§35.3 实测真配对 `strs` Jaccard 中位只有 0.500）；token 是"语义"那一层，本来就该更稳 |

**维度**：四个都是**无固定维度的集合**（用 Jaccard），不是定长向量 —— 与 §35.2 的口径一致。
集合大小中位（正对照 / 目标）：`shape` **318 / 114**、`scal` **7 / 3**、`wconst` **1 / 0**、`stok` **0 / 0**。

**`strs` 权重仍然是 0**（本文一个数字都没用到它）；**58 号的角色标签没有进特征**（§37.4 正对照 40.5% < 基线 44.3%）。

### 43.2 两侧覆盖率（**两个都报**，这是本任务的硬纪律）+ 泄漏探针

```
正对照 = 已定名 348（全部引用 src/*.rs 的 Location）；目标集合 = 没有 src/ Location 的 12,736

特征        正对照命中          目标命中            比值   集合中位 正/目
shape      348/348 = 100.0%   12736/12736 = 100.0%  1.00   318 / 114
scal       348/348 = 100.0%   10803/12736 =  84.8%  1.18     7 /   3
scal_c     348/348 = 100.0%   10801/12736 =  84.8%  1.18     7 /   3
wconst     295/348 =  84.8%    3334/12736 =  26.2%  3.24     1 /   0
stok        93/348 =  26.7%    2171/12736 =  17.0%  1.57     0 /   0
strs_s      94/348 =  27.0%    2201/12736 =  17.3%  1.56     0 /   0
consts     145/348 =  41.7%    2572/12736 =  20.2%  2.06     0 /   0
grams      348/348 = 100.0%   12736/12736 = 100.0%  1.00   102 /  36
```

**按体量分桶（体量混淆检查）** —— 每格 = 命中/样本，正对照% / 目标%：

| 特征 | <256 B | 256–1,024 B | 1,024–4,096 B | ≥4,096 B |
|---|---|---|---|---|
| `shape` | 32/32 100.0%/100.0% | 191/191 100.0%/100.0% | 92/92 100.0%/100.0% | 33/33 100.0%/100.0% |
| `scal` | 32/32 100.0%/**74.5%** | 191/191 100.0%/99.4% | 92/92 100.0%/100.0% | 33/33 100.0%/100.0% |
| `wconst` | 24/32 75.0%/12.4% | 156/191 81.7%/39.0% | 83/92 90.2%/70.0% | 32/33 97.0%/79.4% |
| `stok` | 0/32 0.0%/10.4% | 34/191 17.8%/24.4% | 32/92 34.8%/32.4% | 27/33 81.8%/48.4% |

**三件事必须一起读：**

1. **`shape` 完全没有不对称**（100% vs 100%，两侧都有），所以它的 +2.5 点不可能是覆盖率差造的。
2. **`scal` 有 1.18× 的不对称**，但**按体量分桶后贴齐**（256–1,024 B 这一档 100.0% vs 99.4%），
   不对称集中在 **<256 B 那一档（100% vs 74.5%）**——正对照里的 <256 B 函数是"有名的小函数"，
   几乎人人都带立即数；目标集合的 <256 B 那一档有 **7,494 个**（2,948 个 <64 B + 4,546 个 64–256 B，
   占 58.8%），里面大量是 thunk / 闭包 / 垫片，本来就没有立即数。
   ⇒ 这与 51 号对 `consts` 的处置同性质（体量混淆，不是泄漏），但**必须连这条一起引**。
3. **`wconst` 是唯一"明显不对齐"的新特征（3.24×）**，而它的准确率仍在留出半 +4.3 点
   —— 正因为不对称，**本文不把它当独立证据**：它是 `scal` 的子集，`scal` 已经把这段信息吃完
   （§43.3 的组合行一格都没再涨）。

**泄漏探针（任务书要求的那条纪律）**：`panic::Location` 会把**行号 / 列号 / 文件名长度**当立即数
写进指令，而正对照 348 个**全部**引用 `src/*.rs` 的 Location、目标集合**一个都没有** ⇒
`scal` 天然带着一条"Location 数值投影"的通道。实测：

* **正对照 73/348 = 21.0%** 的函数，`scal` 里至少有 1 个数与它自己引用的 `Location` 重合
  （行号 / 列号 / 文件名长度任一）；**目标集合只有 347/12,736 = 2.7%**（它们引用的是 std/core 的
  `Location`）⇒ **这条通道的"咬痕"两侧差 7.8×**，不是我拍脑袋说有就有；
* 把这三种数**全部扣掉**（`scal_c`）之后，留出半：权重 1 时 **78.2% → 78.2%（逐格相同）**、
  权重 0.5 时 78.2% → 77.6%（**1 个样本**）、权重 2 时 77.6% → 77.6%。
  ⇒ **+5.5 点不是 Location 数值投影给的**（若 21% 的正对照被扣掉"密钥"而精度不动，那就不是它）。

### 43.3 消融：新特征单独 / 与旧特征组合（**两半都报**，`fixtures/fingerprint_newev.tsv` 是同一份数据）

`$PY tools/callgraph_fingerprint.py newev --jobs 16 --bucket-holdout --out fixtures/fingerprint_newev.tsv`
（27 组消融 **墙钟 131.0 s / CPU 见 §43.5**；加性网格 23 组 66.5 s；并列桶留出半 23 组 62.5 s）

| 配置 | 调参半 top-1 / top-5 | **留出半 top-1 / top-5** |
|---|---|---|
| (0) 51 号基线 `size.25 gram2 consts.25 caller.5` | 81.9% / 91.6% | **72.7% / 88.5%** |
| (1a) 单独 `size + shape` | 79.5% / 92.2% | 71.5% / 89.1% |
| (1b) 基线 + `shape` 0.5 / 1 / 2 | 81.9 / 81.9 / 82.5 | **75.2 / 75.2 / 75.2** |
| (1a) 单独 `size + scal` | 30.7% / 60.8% | 30.3% / 61.2% |
| (1b) 基线 + `scal` **0.5 / 1** / 2 | 82.5 / 82.5 / 81.9 | **78.2 / 78.2** / 77.6 |
| (1a) 单独 `size + scal_c` | 30.7% / 60.8% | 30.3% / 59.4% |
| (1b) 基线 + `scal_c` 0.5 / 1 / 2 | 82.5 / 82.5 / 81.9 | 77.6 / **78.2** / 77.6 |
| (1a) 单独 `size + wconst` | 6.6% / 21.1% | 7.9% / 25.5% |
| (1b) 基线 + `wconst` 0.5 / 1 / 2 | 82.5 / 81.9 / 79.5 | 77.0 / 77.0 / 77.0 |
| (1a) 单独 `size + stok` | 0.6% / 4.2% | **1.8% / 3.0%** |
| (1b) 基线 + `stok` 0.5 / 1 / 2 | 81.9 / 81.3 / 80.7 | **72.7 / 72.7 / 72.1**（一格不动） |
| (2a) 基线 + `shape/scal/wconst/stok` | 82.5% / 91.6% | 78.2% / 89.1% |
| (2b) 同上但 `scal`→`scal_c` | 82.5% / 91.6% | 78.2% / 89.1% |
| (2c) 基线 + `shape+scal` | 82.5% / 91.6% | 78.2% / 89.1% |
| (2d) 基线 + `shape+scal_c` | 82.5% / 91.6% | 77.0% / 89.1% |
| (3a) 基线 − `gram` + `shape=2` | 82.5% / 92.2% | 73.9% / 89.1% |
| (3b) 基线 − `gram` + `shape=2` + `scal=1` | 82.5% / 91.0% | 77.0% / 89.1% |

**四条能直接引用的事实：**

1. **出力的只有一个通道：常量**。`scal` 单独（只配 `size`）只有 30.3%（比 `size+hist` 的 23.5% 强，
   但远不够用），叠加到基线上 **+5.5 点**（72.7 → 78.2）；`scal_c` 同上（78.2）⇒ 不是行号通道。
2. **不叠加**：`scal` + `shape` + `wconst` + `stok` 全开（2a）也是 **78.2%**，与只加 `scal` 逐格相同。
   `wconst`（宽常量）是 `scal` 的子集、`shape`（操作数形状）与 `scal` 看的是同一段指令里的不同侧面
   ⇒ 这三个新特征**共享同一份信息**，加起来还是 78.2%。
3. **字符串这一族第三次被否**：`stok` 加进去 **逐格不动**（72.7/72.7/72.1，比基线还可能更差），
   与 §35.3.1 ⑦ 的 `strs_s`（也一格不动）**同一个结论**、不同的实现（精 hash → 语义 token）。
   ⇒ **"真字符串内容语义"这条路在本项目的数据上是关死的**，不是"没试过"。
4. **`gram` 不可替代**：把 `gram` 关掉只用 `shape`（3a）调参半还能到 82.5%（说明两者高度相关），
   但留出半只有 73.9%；再加 `scal` 也才 77.0% < 78.2%。⇒ 机器码形状**不能**顶替助记符三元组。

### 43.4 选择与留出半（**权重只在调参半上选**，规则先定后用）

调参半上 **23 组加性配置全部打平在 82.5%**（差 1 个样本以内 = 0.6% 在这个 n 上分辨不出来），
所以"选哪一组"本身没有信息量。两条都报：

| 选择规则（先定后用） | 选中 | 调参半 | **留出半 top-1 / top-5** |
|---|---|---|---|
| 27 组消融里"调参半最高 −1 样本"的并列桶（19 组），取**非 0 特征最少** | (3a) 基线 − `gram` + `shape=2` | 82.5% / 92.2% | 73.9% / 89.1% |
| **加性网格**（`shape×scal×wconst` = 23 组，tiebreak 只数**新增**特征） | 基线 + `scal=0.25` | 82.5% / 91.6% | **76.4% / 89.1%** ← **预注册选中值** |

> 第一条规则的 tiebreak 是为"只加特征"的网格写的，混进"删 `gram`"的配置就被它打偏了（`gram` 是主力）
> ⇒ 本节**以第二条（加性网格）为预注册选中值**：**留出半 76.4%**。
>
> **并列桶的散布（只报数，不参与选择）**：那 23 组在留出半上最低 **75.2%**、中位 **78.2%**、最高 **78.2%**，
> **23/23 全部高于基线 72.7%**。⇒ "打平的这些组在留出半上普遍好于基线"这件事本身是稳的；
> 但**具体到某组的 ±1.8 点差别是并列内噪声**，不许当成"再调调权重还能涨"。
> ⇒ 本节给的口径是：**留出半 76.4%（预注册选中）/ 期望 76~78%（并列桶）**，不是 78.2% 这个最好值。

### 43.5 一个意外收获：换到**另一个版本**的构建上，同向 +3.4 点

`verify --weights "scal=0.5"`（同一份缓存、同一套真值口径）：

| 目标 | 基线（51 号） | + `scal=0.5` | 变化 |
|---|---|---|---|
| Linux → Windows **2.0.60**（同 ISA，留出半） | 72.7% / 88.5% | **78.2% / 89.1%** | **+5.5** |
| Linux → Windows **early2026**（同 ISA、**另一个版本**，留出半） | 52.9% / 66.4% | **56.3% / 69.7%** | **+3.4** |
| Linux → Android（跨 ISA，留出半） | 6.5% / 17.2% | 6.5% / 17.2% | **0**（本来就是负结论，见 §35.6 第 2 条） |

**early2026 这一行是本节最值钱的旁证**：它是**另一个版本**的构建（行号/内联都漂过，§35.7 第 5 条），
真值只有严格 join 的 227 个 ⇒ 常量通道在那里**同向**起作用，说明 `scal` 抓的不是"这一对构建的巧合"。

### 43.6 复跑命令、并行与墙钟

```bash
$PY tools/callgraph_fingerprint.py build            # 重扫四份构建（**缓存 v6**，本机 2m36s；v5 缓存没有新字段，会直接报错不静默降级）
$PY tools/callgraph_fingerprint.py verify           # 基线：72.7% / 88.5%（与 51 号逐位一致）
$PY tools/callgraph_fingerprint.py newev --jobs 16 --bucket-holdout --out fixtures/fingerprint_newev.tsv
$PY tools/callgraph_fingerprint.py verify --weights "scal=0.5"     # 78.2% / 89.1%（两个版本都 +）
$PY tools/callgraph_fingerprint.py ablate --jobs 15 --coverage     # §35.3.1 ② 的表逐格复现（回归检查）
$PY tools/callgraph_fingerprint.py runall --shards 8 --jobs 8      # 重出 12,736 行夹具：与 v5 **逐字节相同**（回归检查）
```

| 任务 | 项数 | jobs | 池墙钟 | 每项 |
|---|---|---|---|---|
| 消融表（27 组） | 27 | 16 | **131.0 s** | 4.85 s |
| 加性网格（23 组，调参半） | 23 | 16 | 66.5 s | 2.89 s |
| 并列桶留出半（23 组） | 23 | 16 | 62.5 s | 2.72 s |
| 单组留出半（`--jobs 1`） | 1 | 1 | 25.4 s | **25.4 s** |
| **整条 `newev`**（上面四段） | — | 16 / 1 | **291.3 s** | user+sys **3,339 s** ⇒ **11.5×** |
| 重扫四份构建（`build`，1,219 万条指令） | 4 份 | 1 | 156 s | — |

**受控对照（同一条 `_holdout_eval`、同一批目标）**：`jobs=1` 时 **25.4 s/项**，
`jobs=16` 时 **2.72 s/项** ⇒ **9.3×**。**并行不改任何数字**：同一组权重（基线 + `scal=0.5`）
走**串行**的 `verify --weights "scal=0.5"` 与走 **`jobs=16`** 的 `newev`，留出半都是 **78.2% / 89.1%**；
`--jobs` 只改墙钟（§35.3.1 ⑥ 用同一套进程池做过 154.7 s → 23.0 s 的受控实测）。

### 43.7 诚实边界（比上面的 +5.5 重要）

1. **没过 80%。** 27 组消融 + 23 组加性网格，留出半最高 **78.2%**。⇒ 「换证据来源」把天花板从 73%
   抬到 **~78%**，**没有**把这批函数变成"能当结论用的身份"。仍然只有 §35.4 的档位 + 逐条核名可用。
2. **78.2% 只对「已定名 348」这一批成立**，而这批的体量分布比目标集合**大得多**（中位 640 B vs 12,736 里
   58.8% 在 <256 B）。`scal` 的集合大小中位在两侧是 **7 vs 3** ⇒ **12,736 上的期望准确率低于 78%**
   （量级仍是 §35.7 第 7 条说的 ~65%），**本节不给点估计**。
3. **`wconst` 的 3.24× 覆盖率不对称没有解决**：本节的处置是"不当独立证据"（它与 `scal` 不叠加、
   且在留出半上只 +4.3 < `scal` 的 +5.5）。谁要用它，先按 §43.2 的体量表核一遍。
4. **`shape` 的 +2.5 点不叠加**（2c = 78.2 = `scal` 单独），所以它作为独立证据的价值**未证**；
   能说的只有"它不伤害精度、且能部分替代 `gram`（3a 调参半 82.5%，但留出半只有 73.9%）"。
5. **没做的部分**：
   ① `fixtures/callgraph_fingerprint.tsv`（12,736 行的档位夹具）**重跑过、逐字节相同**：
   `runall --shards 8 --jobs 8`（258.6 s）+ `merge` 重出后与 v5 的夹具 `diff` **无差异**
   （档位仍是 高置信 2,399 / 推断 1,092 / 歧义 2,689 / 未知 6,556，multi-claim 82，small-uncalibrated 514）
   ⇒ 默认 `W_SAME` 里四个新特征权重仍是 **0**，**新特征没有偷偷改掉旧结果**；
   ② **没有**做 GPU 版（61 号的 `callgraph_gpu_sim.py` 没动）：本轮最大的一次是 331 查询 × 6,310 候选 × 27 组，
   CPU 进程池 **131 s** 就跑完（整条 `newev` 291 s），**上 GPU 只会更慢**（61 号实测 n=800 时物化开销占 0.70 s，
   总体 0.7×）；四个新特征都是**集合 + Jaccard**，没有定长向量要乘、维度也没变大
   —— 真要上 GPU 的是 61 号那种 13,263 × 51,985 的**全量**检索，不是本节的 331 个正对照；
   ③ 跨 ISA（Android）上 `scal` **一格不动**（6.5%），arm64 侧的 `scal` 有待另外的数据集验证。
6. **本节没有一个数字来自"跑测试"**：`cargo test` 是回归保护，不是复原证据（`AGENTS.md` §0.2）。

### 43.8 与既有章节的关系（不改正文，登记在这里）

* **§35.3.1 ⑤ 的天花板结论不变、但边界要改**：那里写"13 个结构特征怎么组合都过不去 73.3%"仍然成立；
  本节补的是**新特征**能把留出半抬到 76~78%，而**不是**"权重还能再涨"。
* **§37.2 证据轴 ③（常量）** 从"角色线索"升级成"**可用的匹配特征**"：本节给的是同一批魔数
  （`wconst` 的 f32/f64 规范化就是为了 π / 黄金比这类），但**用途不同**（§37 是给角色，本节是给身份）。
  **§37.4 的角色标签仍然不进打分**。
* **§35.2 的 `consts`(F4) 不删**：它是 `scal` 的子集里"只看中等值"的那一段，`ablate` 里 ③/⑫/⑭ 仍然靠它
  复现 §35.3.1 ②。`scal` 是**并列的新列**，默认权重 0，只有 `newev` 会打开。
* **`fixtures/fingerprint_newev*.tsv` 是本节唯一的新夹具**（只文本，无缓存/无二进制）。

## 44. 逐特征**取值范围审计**：6 处阈值全部量化、**没有新的洞能涨**；**78.18%（并列桶最高）**是**平台不是运气**（95% CI [72.1, 84.2]），与 72.7% 的差**显著**（配对 McNemar p=0.0039）（2026-11，任务 63；**引用口径 76.4%，见 §35 开头的「§35 口径块」**）

> **工具**：`tools/fingerprint_audit.py`（新：`scan` / `audit` / `sweep` / `boot`）＋
> `tools/callgraph_gpu_sim.py`（61 号的 GPU 路径，本节给它加了 `scal` 段与 `--weights`）
> **夹具**：[`fixtures/fingerprint_range_audit63.tsv`](../fixtures/fingerprint_range_audit63.tsv)（24 行 × 14 列 + 丢弃量）、
> [`fixtures/fingerprint_ablation63.tsv`](../fixtures/fingerprint_ablation63.tsv)（**318 组**配置两半）、
> [`fixtures/fingerprint_ci63.tsv`](../fixtures/fingerprint_ci63.tsv)（bootstrap/Wilson/McNemar）、
> [`fixtures/callgraph_fingerprint_gpu_ctl348_scal05.tsv`](../fixtures/callgraph_fingerprint_gpu_ctl348_scal05.tsv)（348 行 CPU↔GPU 逐条）
> **本节回答的是 57 号（§43）留下的那一句**：「一个特征的取值范围假设错了，就藏掉了 5.5 个点；
> 其余 15 个特征没人系统审过。」

### 44.0 一句话 + 四问四答

**一句话**：把 16 个特征的**取值域**逐一审过、并把每个被扔掉的那一段都**加回去实测**，
结果是 **没有一个洞能换来精度**：`scal` 的 `|v|≥2` 门槛扔掉 17.3% 的立即数（0/±1，其中 −1 还是
x86-64 最常见的全 1 掩码）、`consts` 的 32 位上限扔掉 857 个 64 位常量、`stok` 的长度 ≥3 扔掉
254 个 2 字符 token、`callee/caller` 整段看不见**间接调用**（Linux 侧 65,597 条，占全部调用点的
64.6%）—— **把这些段全部加回去，留出半 129/165 一格不动、逐格相同**。
⇒ 78.18% 不是「还差一个洞」，它是**平台**：318 组配置里 **186 组恰好落在 129/165，没有一组超过它**。

| 问题 | 结论 | 档位 |
|---|---|---|
| **(a) 每个特征的取值范围有没有洞** | 有 6 处**人为阈值/区间截断**（`consts` 32 位上限、`scal` 的 `|v|≥2` 下限、`stok` 长度≥3、`string_at` 长度 4..96、`callgraph` 只建**直接调用**边、`size` 窗口 [0.70,1.40]）；**能补的都补了**，见 §44.1 | **观测**（扫描器实测，代码行给在表里） |
| **(b) 补上能涨吗** | **不涨，一个样本都不涨**：9 组 `FILL-*` ＋ 95 组 `HOLE-*` 的留出半**全部** = 129/165，与 REF 逐格相同（§44.3） | **观测**（318 组配置，两半都报） |
| **(c) 78.18% 的置信区间** | **78.18%，bootstrap 95% CI [72.12%, 84.24%]**（B=2000，百分位）；Wilson [71.28%, 83.80%]。基线 72.73% 的 CI 是 [66.06%, 79.39%] | **观测**（n=165，只对已定名 348 这一批成立） |
| **(d) 与 51 号 72.7% 的差显著吗** | **显著**：配对 Δ=+5.45 pt，配对 bootstrap CI **[+2.42, +9.09] pt**（不含 0），McNemar **b=0 / c=9，p=0.0039**。⚠ 但**两个 CI 大幅重叠** ⇒ 单看区间是"分不出来"，显著性完全靠**配对**（同一批留出样本），这一条必须连配对一起引 | **观测** |

### 44.1 逐特征取值范围审计表（**本轮的重点，不是调参**）

口径：正对照 = 已定名 348（全部引用 `src/*.rs` 的 `Location`）；目标集合 = 无 `src/` `Location` 的 12,736；
「判别力」= 真配对（331 个可测的 `Location` 真值）上该特征相似度的**均值** − 同 size 窗口内
**随机候选**的均值（零膨胀特征要看均值，只看中位会误判成"没信号"）。
`空/零率` = 该特征在函数上为空（集合型）或为 0（数值型）的比例。

| 特征 | 取值范围 / 口径（代码里的那一行） | 空/零率 正/目 | 大小中位 正/目 | sim 均值 真/随 | 判别力 |
|---|---|---|---|---|---|
| `size` | `end - va`；`sim_log(eps=0.4)` 饱和 | 0.0/0.0% | 640 / 192 | 0.854 / 0.542 | **+0.312** |
| `hist` | 助记符计数，cos | 0.0/0.0% | 25 / 14 | 0.963 / 0.844 | +0.119 |
| `gram` | 助记符 id 三元组，Jaccard | 0.0/0.0% | 102 / 36 | 0.713 / 0.135 | **+0.577** |
| `consts` | `0x100 ≤ \|v\| ≤ 0xFFFFFFFF`，不在节里、不是函数地址 | 58.3/79.8% | 0 / 0 | 0.561 / 0.007 | +0.554 |
| `callee` | 被调者**尺寸**多重集，**只收直接调用** | 1.7/47.3% | 5 / 1 | 0.021 / 0.105 | **−0.084**（反向） |
| `caller` | 调用者尺寸多重集，**只由直接调用反推** | 54.6/56.1% | 0 / 0 | 0.395 / 0.040 | +0.355 |
| `strs` | 字符串 sha1（5 个只读节，4..96 字节，ASCII）| 0.0/76.1% | 1 / 0 | 0.621 / 0.006 | **+0.616（这是泄漏列，权重恒 0）** |
| `strs_s` | `strs` − Rust 源文件路径 | 73.0/82.7% | 0 / 0 | 0.143 / 0.009 | +0.134 |
| `ncal` / `ncall` | 被调者/调用者个数 | 1.7/47.3%；54.6/56.1% | 5/1；0/0 | 0.009/0.139；0.671/0.091 | −0.130；+0.580 |
| `cbsig` / `rbsig` | 被调者/调用者**整函数 sha1** 集合 | 1.7/47.3%；54.6/56.1% | 5/1；0/0 | **0.000 / 0.000** | **0.000（两侧非零率都是 0%）** |
| `shape` | 操作数形状三元组（抹掉寄存器号/立即数/偏移）| 0.0/0.0% | 123 / 40 | 0.459 / 0.040 | +0.419 |
| `scal` | **全部** IMM，`\|v\| ≥ 2`，不在节里、不是函数地址，取 **abs** | 0.0/15.2% | 7 / 3 | 0.682 / 0.099 | **+0.583** |
| `wconst` | `\|v\| ≥ 0x10000` ＋ f32/f64 位型规范化 | 15.2/73.8% | 1 / 0 | 0.956 / 0.036 | +0.920 |
| `stok` | 非 `.rs` 字符串的 token，**长度 ≥3** | 73.3/83.0% | 0 / 0 | 0.350 / 0.045 | +0.305 |

**四条从这张表上直接读出来的事实**：

1. **`cbsig`/`rbsig` 是死特征**：两侧**非零率都是 0%**——被调者身份用的是**整函数 sha1**，
   跨 LLVM 构建只要差一个立即数/偏移就完全不同，只有 ICF 合并过的**逐字节相同**函数才可能相同。
   ⇒ 这两列权重是 0 不是"没试"，是**结构上不可能**（`add-one-in` 实测也是 0，§44.4）。
2. **`callee`/`ncal` 是**负**信号**（真配对 0.021 < 随机 0.105）：被调者个数在真配对之间差得比随机还远 ——
   因为内联决策在两份构建里不同（同一份源码的 5 个调用在另一侧被内联成 2 个）。⇒ 权重 0 是对的。
3. **`caller` 的空集率 54.6%（正）/56.1%（目）** 是**两侧对称的**，所以它不是泄漏；但它是
   **半空特征**：一半样本在这个特征上"没有值可算"，而它在基线里占 **0.5** 的权重预算（见 §44.4 的 LOO）。
4. **`strs` 的 +0.616 就是泄漏本身**（正对照 100% 带自己的 `src/*.rs`，目标 3%），本节一个数字都没用它。

### 44.2 每个阈值**实际扔掉了多少**（Linux 一侧的指令/字符串，逐条可复算）

`fingerprint_audit.py scan` 用**同一套扫描器**（同一份 capstone 循环、同一套过滤条件）把被扔掉的那一段
重新算出来，并对每个条件计数：

| 阈值（`callgraph_fingerprint.py` 里的那一行） | 正对照 348 | 目标 12,736 | 备注 |
|---|---|---|---|
| IMM 操作数总数 | 34,570 | 360,085 | 分母 |
| `\|v\| < 2`（**`scal` 的下限**挡掉） | 5,964 = **17.3%** | 54,779 = **15.2%** | 其中 `v=0` 2,318 / `v=+1` 2,585 / `v=-1` 1,061 |
| 落进某个节（当地址扔） | 19,609 | 164,049 | 56.7% 的 IMM 是 RIP 相对地址 |
| 是函数地址（当地址扔） | 0 | 0 | 本工具口径下一条都没有 |
| `< 0x100`（**`consts` 的下限**挡掉） | 13,668 | 182,104 | **57 号就是从这里捡到 5.5 点的** |
| `> 0xFFFFFFFF` 或 `< -2^31`（**`consts` 的 32 位上限**挡掉） | 857 | 5,750 | 2.5% / 1.6% 的 IMM；只有 `wconst` 收（默认权重 0） |
| **间接调用**（`icalls`，算了但**从来没进打分**） | 8,862 | 55,501 | Linux 侧 `call *disp(%rip)` 56,263 条 / `call reg` 5,129 条 / `call *mem` 4,205 条 = 65,597 |
| 直接调用点落不进 universe | 7 | 1,554 | 垫片 / 函数中部 |
| 字符串引用（只读节内） | 5,337 | 28,845 | |
| 其中 `string_at` 解不出 | 2,143 = 40.1% | 20,877 = **72.4%** | 长度 <4、长度 >96、非可打印、或本来就不是字符串 |
| 长度 1..3（`_cstr` 的 `n<4` 挡掉） | 36 | 939 | |
| token 被 `长度≥3` 门槛挡掉（条数） | 254 | 2,209 | `id`/`hp`/`ui`/`xy` 这一族 |

**三件必须一起读的事**：

1. **`scal` 把 `consts` 的下限从 0x100 挪到 2，而没有挪到 0 或 1** ⇒ 0/±1 这一档**至今整段看不见**。
   这是本轮唯一"与 5.5 点同性质"的洞（同样的门槛、同样的量级：17.3% 的 IMM）。
   把它加回去（`scal0` = `scal ∪ {0,1}`、以及"用 0/+1/−1 的计数直方图"两种编码）**都没有涨**（§44.3）。
2. **`consts` 的 32 位上限扔掉的 857 个常量里，绝大多数是 64 位掩码/魔数**（`0xFFFFFFFFFFFFFFFF`
   会以 `-1` 出现，于是 `|v|=1` ⇒ 同时被 `scal` 的下限挡掉 ⇒ **三种常量特征全都看不见它**）。
   加回去（`c64` / `scal64`）同样**没有涨**。
3. **调用图这条边是"只建直接调用"**，而两份构建对这件事的**口径根本不同**：
   Linux `.so` 有 **56,263** 条 `call *disp(%rip)`（走 GOT 槽的间接调用），Windows DLL 只有 **127** 条
   ⇒ 同一份源码，Linux 侧丢掉的调用边比 Windows 侧多两个数量级。
   ⇒ `callee`/`caller`/`ncal`/`ncall`/`cbsig`/`rbsig` 这 6 个特征的**两侧本来就不可比**，
   这不是"补一个值"能修的（要补就得把 GOT 槽的**指向**解出来，而那又把"哪一侧有槽"变成新的不对称）。
   `icalls` 作为**计数**特征加回去也没有判别力（真配对 0.000 vs 随机 0.011）。

### 44.3 漏洞补丁 ＋ 消融：**318 组配置，0 组超过 78.18%**

```bash
$PY tools/fingerprint_audit.py sweep --jobs 30 --out fixtures/fingerprint_ablation63.tsv
# 318 组 × (166 + 165) 行 × 2,243,626 个窗口内候选对 = 7.13 亿次 pair-score
# 墙钟 1525.0 s（jobs=30）；留出半**只报数**，权重只在调参半上选
```

**规模**（这是"该不该上 GPU"的依据，§44.6）：每组配置 **331 行**（正对照两个半，166 + 165）、
**2,243,626 个候选对**；318 组 ⇒ **7.13 亿次** pair-score；30 进程墙钟 **1525 s**。

| 组 | 配置数 | 留出半 top-1 的最好值 | 有没有超过 REF |
|---|---|---|---|
| `FILL-*`（把 9 个洞逐个加回 REF） | 9 | **78.18%** | **0 组** |
| `HOLE *`（6 个洞权重组合网格） | 95 | **78.18%** | **0 组** |
| `GRID`（`scal`×`consts`×`shape`×`gram` 权重网格） | 180 | **78.18%** | **0 组** |
| `SUB4`（{`gram`,`consts`,`shape`,`scal`} 的 2^4） | 16 | 78.18%（`gram+scal`） | 0 组 |
| `LOO-*` / `ADD-*`（留一 / 加入） | 5 + 11 | 78.18%（`−size`、`−consts`） | 0 组 |
| **合计** | **318** | **78.18%** | **0 组** |

**① 9 个补丁，一个样本都不动**（两半都报，`n=166 / 165`）：

| 补丁（加进 REF = `size.25 gram2 consts.25 caller.5 scal.5`） | 调参半 top-1/top-5 | 留出半 top-1/top-5 |
|---|---|---|
| `scal0=0.5`（**把 `scal` 的 `\|v\|≥2` 门槛去掉**） | 82.5 / 91.6 | **78.2 / 89.1** |
| `small=0.5`（只加 0/±1 这一个集合） | 82.5 / 91.6 | **78.2 / 89.1** |
| `imm01=1.0`（0/+1/−1 的**计数直方图**余弦） | 82.5 / 91.6 | **78.2 / 89.1** |
| `c64=0.5` / `scal64=0.5`（`consts` 的 32 位上限挡掉的 64 位常量） | 82.5 / 91.6 | **78.2 / 89.1** |
| `stok2=0.5` / `stokx=0.5`（2 字符 token / 只加被扔掉的那一段） | 82.5 / 91.6 | **78.2 / 89.1** |
| `icall=0.3`（间接调用条数） | 82.5 / 91.6 | **78.2 / 89.1** |
| `scal_sgn=0.5`（`scal` 的**带符号**版，测"取 abs 丢符号"） | 82.5 / 91.6 | **78.2 / 89.1** |

> **⚠ 这一张表最值钱的地方是它"什么都没变"**：`scal0` 少了 `scal` 的门槛、`stok2` 多了 254 个 token、
> `icall` 把 8,862 条边变成计数 —— 三种完全不同性质的补丁，在 331 个样本上**连一个 top-1 都没翻**。
> 这与 §44.1 的"判别力"列**不矛盾**：那些洞**确实有判别力**（真配对的 sim 明显高于随机），
> 但它们携带的信息**已经被现有特征吃完**（`c64 ⊂ scal`；0/±1 人人都有，Jaccard 里等于常数；
> 2 字符 token 在两侧都稀）⇒ **判别力 ≠ 边际准确率**，这是本轮的方法论结论。

**② 留一法 / 加入法**（REF 里权重非 0 的做"留一"，权重 0 的做"加入"，两半都报）：

| 配置 | 调参半 | 留出半 | Δ留出半 top-1 |
|---|---|---|---|
| BASE（51 号基线） | 81.9 / 91.6 | 72.7 / 88.5 | — |
| **REF**（BASE + `scal=0.5`） | 82.5 / 91.6 | **78.2 / 89.1** | 基准 |
| − `gram` | 69.9 / 83.7 | **70.9 / 86.1** | **−7.3**（主力） |
| − `scal` | 81.9 / 91.6 | **72.7 / 88.5** | **−5.5** |
| − `caller` | 83.1 / 91.0 | 77.6 / 89.1 | −0.6（调参半反而 +0.6 ⇒ 噪声） |
| − `size` | 82.5 / 91.0 | 78.2 / 89.1 | **0.0**（top-5 −0.6） |
| − `consts` | 82.5 / 91.6 | 78.2 / 89.1 | **0.0** ← **§35 的"−1.8/−1.2 点"在 `scal` 在场时不再成立** |
| + `hist` / `strs_s` / `callee` / `cbsig` / `rbsig` / `ncal` / `ncall` / `wconst` / `stok` / `shape` / `cls`（各 0.5） | 82.5 / 91.6 | **78.2 / 89.1** | **全部 0.0**（11 组逐格相同） |

**特征重要性排序（按"拿掉它留出半掉多少"，只列非 0）**：`gram` **7.3** ＞ `scal` **5.5**
＞ `caller` 0.6（且方向不稳）＝ `size` 0.0(top-5 −0.6) ＝ `consts` 0.0
＞ 其余 11 个 **0.0**（加进去逐格不动）。

**③ 2^4 子集枚举（{`gram`,`consts`,`shape`,`scal`}）**：最好的三组都是 **78.18%** ——
`gram+scal`、`gram+consts+scal`、`gram+consts+shape+scal` 与 `REF` 逐格相同；
去掉 `gram` 最好只有 78.2%（`consts+scal`，但调参半 80.7% 明显更低）；去掉 `scal` 最高 73.9%。
⇒ **`gram` 与 `scal` 是仅有的两个不可替代的通道**，`consts`/`shape` 都是冗余列。

**④ 选择（预注册规则先定后用）**：调参半最高 83.13%（`LOO-caller`，138/166），
并列桶（≥ 最高−1 个样本）**208 组**；按「非 0 特征最少」选中的是
`size.25 gram1 caller.5 scal.25`（4 个特征）⇒ **留出半 77.0%**。
并列桶在留出半上的散布：**76.36% ~ 78.18%（中位 78.18%）**。
⇒ 与 57 号的结论一致：**"选哪一组"本身没有信息量**，±1.8 点是并列内噪声；
预注册选中值（77.0%）低于 REF 的最好值（78.2%）这件事，正是"不许拿留出半挑配置"的理由。
（77.0 与 57 号那条规则选中的 **76.4** 只差 **1 个样本** —— 两条预注册规则、两个网格各自选中，
见 §35 开头口径块的「口径注」；**引用值仍是 76.4%**。）

### 44.4 78.18% 的置信区间与显著性（**这是 57 号缺的那一根误差棒**）

```bash
$PY tools/fingerprint_audit.py boot --jobs 4 --B 2000 \
    --configs "BASE,REF,LOO-caller（REF − caller）,hole:imm01=1,hole:stok2=0.5,hole:icall=0.3" \
    --out fixtures/fingerprint_ci63.tsv
```

| 配置 | 留出半点估计 (n=165) | **bootstrap 95% CI**（B=2000，百分位） | Wilson 95% CI |
|---|---|---|---|
| BASE（51 号 72.7%） | 72.73%（120/165） | **[66.06%, 79.39%]** | [65.47%, 78.95%] |
| **REF（78.18%）** | **78.18%（129/165）** | **[72.12%, 84.24%]** | [71.28%, 83.80%] |
| `LOO-caller`（调参半最高） | 77.58%（128/165） | [70.91%, 83.64%] | [70.63%, 83.27%] |
| `hole:imm01=1` / `hole:stok2=0.5` / `hole:icall=0.3` | 78.18%（129/165） | [72.12%, 84.24%] | [71.28%, 83.80%] |

**与 51 号 72.7% 的差是否显著**（同一批留出样本 ⇒ **配对**检验）：

| 比较 | Δtop-1 | 配对 bootstrap 95% CI | McNemar（b/c） | p |
|---|---|---|---|---|
| REF − BASE | **+5.45 pt** | **[+2.42, +9.09] pt**（不含 0） | **0 / 9** | **0.0039 ✔ 显著** |
| `LOO-caller` − BASE | +4.85 pt | [+1.21, +9.09] pt | 2 / 10 | 0.0386 ✔ 显著 |

**三条必须一起引的话**：

1. **±6 个点的误差棒**（78.18% 的 CI 宽 12.1 pt）。n=165 就是这个分辨率，**任何小于 ~6 点的
   配置间差别都测不出来** —— 这正是 §44.3 里"186 组并列在 129/165"的数学原因。
2. **两个 CI 大幅重叠**（72.73% 的 [66.1, 79.4] 与 78.18% 的 [72.1, 84.2]）⇒ **不配对就分不出来**。
   显著性来自配对：`+5.45 pt`、`b=0 / c=9`（**新配置赢了 9 个样本、一个都没输**）、p=0.0039。
   配对合法的前提是"同一批样本、同一套真值、同一个窗口"，三条都成立（`split_half_addrs` 按地址 sha1 分半）。
3. **b=0 是个强结论但样本很小**：9 个翻转全是"从错到对"，方向单一 ⇒ 不是噪声；
   但 9 这个数目也说明 **78.18% 与 72.73% 的差其实就是 9 个函数**。

### 44.5 GPU：**只用于全量检索**，13,263 × 51,985 实测 4.90 s / 407.9 MB，348 正对照逐条一致

61 号的 GPU 路径原本只物化 `size/consts/caller/gram` 四段；57 号的 `scal` 不在里面 ⇒
"GPU 与 CPU 一致"验的会是一个**没人用的配置**。本节给它补了 `scal` 段（CSR multi-hot，
`--weights` 可覆盖），再用**审过的配置**（`BASE+scal=0.5`）跑全量：

| 项 | 数 |
|---|---|
| 行 × 候选池 | 13,263 × 51,985（**100,520,308 个窗口内候选对**） |
| 特征列 | **54,386** = 8 连续 + `gram` 41,512 + `consts` 5,860 + **`scal` 7,006** |
| `scal` 段非零 | Linux **64,680** / Windows **235,353** |
| 墙钟 | **计算 3.97 s ＋ 物化 0.92 s = 4.90 s**（分阶段：caller 2.00 / sparse 0.92 / fuse 0.66 / topk 0.27 / size 0.11） |
| 显存峰值 | **`peak_alloc_MB = 407.9`**（保留 626 MB） |
| 稠密 vs 稀疏自测 | `gram` / `consts` / **`scal`** 三段各抽一块真·`A@Bᵀ` 对拍：`max_abs_diff = 0.0`，mismatches 0（257,309 + 126,237 + 60,701 格） |
| **348 正对照** | **top-1 348/348、top-5 348/348 逐条相同**，`max_abs_dscore = 1.1e-16` |
| 12,736 目标集 | top-1 **12,735/12,736**、top-5 12,733/12,736（3 行是 1 ulp 并列换位，见下） |

**那 3 行为什么不同**（不是实现 bug，与 §42.4.3 同一个成因）：`0x5ad6d0` 的两个候选
CPU 侧是 `0.48993289296426984` vs `0.48993289296426978`（差 **1 ulp = 6e-17**），GPU 侧两者都是 `...978`
⇒ 精确并列，CPU 按 1 ulp 排、GPU 按地址排 ⇒ **这一行的 top-1 翻了**。
`0x735a70` / `0x94b720` 是第 2–5 名的同类换位。`--selftest` 的 `log_ulp` 复测：
200,000 个尺寸比里 **199,618 逐位相同（99.809%）**、382 个差 1 ulp、0 个差 >1 ulp。

**加速比（三条轴分开报，都必须连配置一起引）**：

| 轴 | 配置 | 墙钟 | 相对 GPU |
|---|---|---|---|
| **GPU** | RTX 4060 Laptop（sm_89，7857 MiB），torch 2.6.0+cu124 | **4.90 s**（含物化 0.92） | 1× |
| CPU 16 进程 | 同机同权重，`--shard i/16` × 16 + `merge` | **137.6 s**（各片 137.6 s，合计 CPU **2,202 s**） | **28.1×** |
| CPU 单进程（小规模对照） | `--limit 800`（同一批 800 行、692,080 对） | **2.95 s**（4.26 µs/对） | GPU 同规模 **0.95 s**（物化 0.78 + 计算 0.17，peak 183 MB）⇒ **GPU 3.1× 更快** |

> ⚠ **本轮 CPU 的 µs/对 比 §42 慢一倍**（21.9 vs 11.25 µs/对）：机器上同时有别的 agent 在跑
> （30 进程 sweep 刚结束、另有 66/67 两个 agent）。⇒ **28.1× 是负载下的数**，
> 不要与 §42 的 24.4×／252× 比大小；要引用就引"同一次会话里 CPU 与 GPU 是同一台机器同一批数据"。

### 44.6 为什么**没有**把 318 组消融放到 GPU 上（任务书 §63.0 的前提被证伪）

任务书 §63 的算账是「数百组 × CPU 1131 s/组 = 数天 ⇒ 必须 GPU」。**那个 1131 s 是"全量 13,263 行"的成本**；
本节的消融跑的是**331 个正对照**（166 + 165），每组 **2,243,626 个候选对** ⇒ 一组的 CPU 成本比全量低
**~38 倍**。实测：**318 组 = 1525 s（30 进程）**。⇒ **前提不成立，sweep 不需要 GPU。**

真正的原因不是"GPU 慢"（本轮实测 n=800 时 GPU 反而 **3.1×** 更快，61 号那个 0.7× 是**每对 11.25 µs 的
大函数**形状上的数，与本轮 4.26 µs/对的小函数不可比），而是**形状不对**：

* 61 号的 GPU 路径是一个 **top-K 检索器**：整份池物化一次、逐行吐排名；它**不吐"每个特征的相似度"**。
* 而 318 组权重要的是**同一批相似度的加权和**（相似度与权重无关 ⇒ 只该算一次）。
  正确的 GPU 设计是"物化一次 `331 × 候选 × 18 特征` 的相似度张量（约 40M 个 float64 = 320 MB），
  再把 318 组权重当矩阵乘"。**这个设计我没做**（它还要求把 9 个洞特征从审计扫描器物化进 GPU 路径，
  以及逐位复刻 `score_same` 的加法顺序）；按 tensor 规模**推断**是秒级，但**本轮没有实测**。
* ⇒ 本节只声称实测过的那一条：**全量检索上 GPU 值 28.1×（16 进程）、4.90 s、407.9 MB**。
  消融的 25 分钟墙钟是可接受的，用它换"逐位复刻 CPU 打分器"的确定性。

### 44.7 遗留 / 未做 / 诚实边界

1. **一个洞都没找到能涨的**——这是合格结论，不是没做事：6 处阈值/截断全部量化（§44.2）、
   9 个补丁全部实测（§44.3）、判别力与边际准确率分开报（§44.1）。
   **没有**声称"已到理论极限"：`scal0`/`c64`/`stok2` 的判别力是真的，只是被现有特征吃掉了。
2. **78.18% 只对"已定名 348"这一批成立**（体量中位 640 B，目标集合中位 192 B、58.8% <256 B）；
   12,736 上的期望准确率**仍低于 78%**（§43.7 第 2 条不变）。**本节不给点估计。**
3. **±6 点的误差棒**：n=165 ⇒ 置信区间宽 12 pt。任何"某配置比某配置好 1~2 点"的说法在这批数据上都
   **不可判定**（186 组并列即为此）。
4. **`icall`/`ncal` 那条负结论的正对照**：`icall` 的判别力 0.000（真 0.000 vs 随机 0.011）不是"没算"，
   而是**算了**（§44.2：Linux 侧 65,597 条间接调用逐条计数过），并且**加进打分也不动**（§44.3）。
5. **`caller` 的 54.6% 空集率**是"只建直接调用边"的必然后果（Linux 侧 64.6% 的调用点是间接的）。
   本轮**没有**去解 GOT 槽的指向（那会让"哪一侧有槽"变成新的不对称，见 §44.2 第 3 条）。
6. **没有**做 Android 侧的取值范围审计（跨 ISA 是 §35.6 的负结论）；
   `arm64` 扫描器的丢弃段（`\u` 立即数、`adrp` 偏移）本轮**未审**。
7. **本节没有一个数字来自"跑测试"**（`AGENTS.md` §0.2）。

### 44.8 复跑命令

```bash
export CFGFP_CACHE=<v6 缓存目录>            # 57 号建的，别重扫
export CFGFP_AUDIT_CACHE=<审计缓存目录>      # 本工具自己的：只存"丢弃段"的计数与集合
$PY tools/fingerprint_audit.py scan  --tags linux,win,win_old     # 2m05s（13263/51985/43096）
$PY tools/fingerprint_audit.py audit --out fixtures/fingerprint_range_audit63.tsv
$PY tools/fingerprint_audit.py sweep --jobs 30 --out fixtures/fingerprint_ablation63.tsv   # 1525 s / 318 组
$PY tools/fingerprint_audit.py boot  --jobs 4 --B 2000 --configs "BASE,REF" \
        --out fixtures/fingerprint_ci63.tsv
# GPU 全量（必须用 cuda_run / 宿主侧；bash 沙箱里看不到 /dev/nvidia*）
<gpu-python> tools/callgraph_gpu_sim.py gpu --tools tools --reference-root <仓库根> \
    --cache <v6 缓存目录> --weights "scal=0.5" --selftest --profile \
    --out gpu-full.tsv --report gpu-full.json        # 4.90 s，peak 407.9 MB
# CPU 基线（16 进程）与对拍
for i in $(seq 0 15); do <py> tools/callgraph_gpu_sim.py cpu --weights "scal=0.5" \
    --shard $i/16 --out sh$i.tsv & done; wait
<py> tools/callgraph_gpu_sim.py merge --out cpu-full.tsv sh*.tsv
<py> tools/callgraph_gpu_sim.py check --cpu cpu-full.tsv --gpu gpu-full.tsv \
    --controls-out fixtures/callgraph_fingerprint_gpu_ctl348_scal05.tsv
```

### 44.9 与既有章节的关系

* **§43 的 78.2% 与 76.4% 都在本轮逐位复现**（`GRID scal0.5 consts0.25 shape0 gram2` = 78.2；
  `scal0.25` = 76.4）⇒ 三份实现的打分器一致（`CF.score_same` / `score_audit` / GPU 融合段）。
* **§35 的两条数字要按本节改口径**（见 §35.11 的后记）：`consts` 的"−1.8/−1.2 点"在 `scal` 在场时
  是 **0.0/0.0**；"天花板 ≈73%"已被 §43/本节改成 **78.18% ± 6**。
* **§42 的 GPU 结论不变**（只换算力不换特征）；本节把它的**特征段扩到 `scal`**，
  并给出"审过的配置"上的 348/348。

### 44.10 建议的下一步（按性价比排）

1. **别再调权重，也别再找"取值范围"的洞**：6 处阈值全量化、104 组补丁全实测、186 组并列在 129/165
   ⇒ 这条路在本数据上**已经走完**。再投入只能换"更小的误差棒"，换不来精度。
2. **要动就动证据来源，不是动口径**：`gram`(7.3) 与 `scal`(5.5) 是仅有的两个通道，而 `scal` 已把
   "立即数"这一层吃干。下一个候选不是"更多常量"，而是**被调者的身份**——但 `cbsig` 证明
   "整函数 sha1"这条路是死的（跨 LLVM 构建 0% 重合），可行的替代是
   **被调者的助记符三元组**（`grams` 的"二阶"版本），它与 `gram` 同构、且跨构建稳定。**本轮没做**。
3. **增大 n 比换特征更值钱**：现在 165 个样本 ⇒ ±6 点。若能把真值扩到 500+（例如接受
   "集合锚"的 join，或把 `Location` 双向唯一放宽到"文件+行号唯一"），所有配置间比较才有分辨力。
4. **`size` / `consts` 可以直接删**（留出半 0.0），把 0.25 的权重预算让给 `scal`；但**先扩 n 再删**，
   否则分不清"真的冗余"与"±1 个样本"。
5. 若真要上 GPU 做消融：按 §44.6 的"物化一次相似度张量 + 318 组加权和"重写，
   并**先**把 9 个洞特征从审计扫描器物化进 GPU 路径（按 tensor 规模**推断**是秒级，**未实测**）。

## 45. 把**间接调用**建成边：四份构建 × 直接/指针/取地址 三列；6 个"不可比"特征改到两侧可比 ⇒ **判别力 −0.126 → +0.696，但留出半仍是 76.4%（预注册）/ 78.2%（并列桶最高）**（2026-11，任务 70）

> **工具**：`tools/callgraph_indirect.py`（新；`build` / `four` / `graph` / `selftest` / `cover` / `discrim` / `bench` / `pairs` / `emit`）
> **夹具**：[`fixtures/callgraph_indirect.tsv`](../fixtures/callgraph_indirect.tsv)（四份构建 **120,953** 行 × 7 列，逐函数三列）、
> [`fixtures/callgraph_indirect_cov70.tsv`](../fixtures/callgraph_indirect_cov70.tsv)、
> [`fixtures/callgraph_indirect_discrim70.tsv`](../fixtures/callgraph_indirect_discrim70.tsv)、
> [`fixtures/callgraph_indirect_bench70.tsv`](../fixtures/callgraph_indirect_bench70.tsv)、
> [`fixtures/callgraph_indirect_pairs70.tsv`](../fixtures/callgraph_indirect_pairs70.tsv)
> **本节回应的是 §44.1 第 3 条**那句被搁置的话：「`callee`/`caller`/`ncal`/`ncall`/`cbsig`/`rbsig`
> 这 6 个特征的**两侧本来就不可比**，这不是"补一个值"能修的」。

### 45.0 一句话 + 四问四答

**一句话**：间接边**修好了**（Linux 侧 52,576 个落定调用点、2,068 个目标函数，Windows 侧 1 条 —— 差距是真的），
6 个特征也**真的从"不可比"变成"可比"**（判别力 `ncal` **−0.126 → +0.696**、`callee` **−0.079 → +0.497**；
正对照/目标集合的可得率比值 1.87 → 1.41），**在只靠这 6 个特征的配置上留出半 67.3% → 72.1%（+8 个样本，
配对 b/c=9/1，McNemar p=0.0215）**；但**叠到现有最优配置（`gram`2 + `scal`）上边际是 0**
（REF + `callee_a=.5`：129 → 127，b/c=0/2，p=0.5）⇒ 预注册规则仍然选中 `scal=0.25`，
**留出半 76.4%（预注册）/ 78.2%（并列桶最高）/ 基线 72.7%，与 §43/§160 逐位相同，纪录不动。**

| 问题 | 结论 | 档位 |
|---|---|---|
| **(a) 间接边解析成多少（四份构建）** | Linux **52,576** 个落定调用点（去重 **28,432** 条边）/ Windows 2.0.60 **1** / early2026 **1** / Android **0**；与 58 号的 34,374 / 52,577 / 1,472 **三列全部对上**（§45.2 逐列对账） | **观测**（`selftest` 用已知槽 `0x9bac98`/`0x9bc020` 正对照） |
| **(b) 一个槽多处写入怎么办** | **四份构建里多目标槽 0 个**（Linux 24,502 个静态槽里 24,501 个是重定位写、只有 1 个是代码写；Windows 38,355 个全是重定位写）；**保留逻辑**用合成双写者验过（2 个目标都留），所以"0"是事实不是 bug | **观测** + `selftest` 正对照 |
| **(c) 6 个特征改成两侧可比了吗** | 改了：图 = **直接边 ∪ 已落定指针边**，两侧同一口径。覆盖率、判别力、只用这 6 个特征的准确率**三样都动了**（§45.4/§45.5） | **观测** |
| **(d) 过了 80% / 破了 78.2% 吗** | **没有，而且没动**：预注册 **76.4%**、并列桶最高 **78.2%**、基线 **72.7%**，三个数与 §43/§160 逐位相同 | **观测**（n=165） |

### 45.1 图怎么建的：四档落定，**两档是观测、两档是推断**

| 档 | 形态 | 落定方式 | Linux 落定数 |
|---|---|---|---|
| **A** | `call *disp(%rip)` | `.rela.dyn` 的 `R_X86_64_RELATIVE` addend（`sym_match.Elf.rel`，24,501 条）；PE 侧是 `.reloc` 的 `DIR64` 槽 + 磁盘真值 | 52,576 个调用点 |
| **B** | `call *%reg` | 函数内**有界**寄存器回溯（窗口 ≤12 条指令；`lea`/`mov imm`/`mov reg,[rip+slot]` 三种定义；`call`/`jmp`/`ret` 清状态，`jcc` 不清） | **0** |
| **C** | `call *(%reg+disp)` | 同上回溯**基址**；基址是静态地址 ⇒ 有效槽 = base+disp 再按 A 落定（虚表/回调表） | **0** |
| **D** | 槽被**代码**写（不是重定位） | `lea reg,[fn]` + `mov [rip+slot],reg` 这类"注册回调"写；**一个槽多处写入 ⇒ 保留全部目标** | 1 个槽 |

* **B/C 落定 0 条不是"没实现"**，是这份二进制的形态决定的：9,334 个寄存器间接调用点前面
  都是 `mov rax,[rbx+0x18]`（对象字段里的虚表指针），基址是**堆上指针**，静态无从落定 ⇒ 当**未知**报。
  这条与 58 号"落不定的 3,686 个当未知报，不猜"是同一条纪律，只是量更大（3,686 + 9,334）。
* **A 档为什么这么多**（56,262 条 `call *disp(%rip)`，比直接调用还多）：52,576 条落在 `.got` 的
  **2,276 个槽**上，指向 **2,068 个本地函数**，其中**只有 23 个同时也是直接调用目标**。
  top 槽 `0x9ba5a0` 被 **9,829 个调用点**调、指向 16 B 的 `jmp` 垫片 `0x528070`（折叠后是 `0x8f35c0`）。
  ⇒ 这些是对**静态链接进本 `.so` 的 libstd 函数**的 GOT 调用（ELF 的符号抢占：
  `-fno-plt` + 默认可见性 ⇒ 编译器不敢发 `call rel32`）。
  **同一份源码，Windows 侧这些调用是 `call rel32`**（PE 没有符号抢占）：Windows 的
  `call *disp(%rip)` 只有 **119** 条，其中 **118 条是 IAT 导入**（值指向别的 DLL，落不到本地函数）。
  ⇒ **63 号那句"两侧本来就不可比"的根因在这里，而且它是可以用"把边补进图"来修的** ——
  Linux 侧丢了 52,576 条边，Windows 侧一条都不丢。**这条是本节最值钱的观测。**

### 45.2 四份构建的三列 + 与 58 号逐列对账

`$PY tools/callgraph_indirect.py build --jobs 16 && $PY tools/callgraph_indirect.py four`

| 构建 | 函数 | 直接边（去重） | 指针边（去重） | 落定调用点 | 未落定调用点 | 被取地址函数 | 槽 | 多目标槽 |
|---|---|---|---|---|---|---|---|---|
| linux 2.0.60 | 13,263 | **34,374** | 28,432 | **52,576** | 13,020 | 758 | 8,232 | 0 |
| android 2.0.60 | 12,609 | 88,575 | **0** | 0 | 6,522 | 562 | 4,920 | 0 |
| win 2.0.60 | 51,985 | 323,212 | **1** | 1 | 15,837 | 1,033 | 13,856 | 0 |
| win early2026 | 43,096 | 242,838 | **1** | 1 | 51,110 | 882 | 7,350 | 0 |

调用点分类（每个 `call` 一条，按形态）：

| 构建 | 直接 | `call *disp(%rip)` | `call *%reg` | `call *(%reg)` | `blr` / `br`(arm64) |
|---|---|---|---|---|---|
| linux | 35,939 | **56,262** | 5,129 | 4,205 | — |
| android | 147,087(`bl`) | 0 | 5,856 | 0 | 666 |
| win | 323,769 | **119** | 3,170 | 12,549 | — |
| win early2026 | 243,337 | 120 | 13,579 | 37,412 | — |

**与 58 号（§37.1）的对账 —— 三列全部对上，差的两处都是口径：**

| 58 号的数 | 本节的数 | 判定 |
|---|---|---|
| 直接 `call rel32` **34,374** | **34,374** | **逐位一致**（35,939 个调用点里 1,565 个落不进函数宇宙 ⇒ §44.2 报的 1,554 同量级） |
| 指针 `call *slot` **52,577** | 落定调用点 **52,576**、去重边 **28,432** | **1 个的差**来自分片边界让 `disasm_all` 的跳洞策略多/少一条指令（§45.6 的分片不变性实测：边集合逐条相同）；58 号那张表**没去重**（同一函数反复调同一槽算多次） |
| 取地址 **1,472 个函数** | **758**（真·取地址） | **口径不同，不是矛盾**：58 号的口径 = 「任一操作数的地址**正好**是函数起点（`tgt in U`）且**含 `jmp` 尾调用**」。按同一口径复算 = **1,472 逐位一致**；去掉 `jmp` 是 **772**；用 `owner_of`（落进函数体就算）且不含 `jmp` 才是 758 |
| 指针边救回"零直接调用者" **2,045** | **2,045** | **逐位一致** |
| 地址入槽函数 **5,457** | 5,676 | 口径（我用 `owner_of`，含函数中部地址） |

### 45.3 多目标槽：**0 个**，但保留逻辑是验过的

任务书要求"一个槽被多处写入时要保留多目标，不许猜一个"。实测：

* **Linux**：24,502 个静态槽 —— 24,501 个写者是重定位（`.rela.dyn` 一条对应一个槽，结构上不可能重复），
  **1 个**写者是代码（114 条 `mov [rip+X], *` 里只有这一条存的是函数地址，其余是普通可变全局）。
* **Windows 2.0.60 / early2026**：38,355 / 28,149 个槽，**全部**是 `.reloc` DIR64 写，0 个代码写。
* ⇒ **四份构建的多目标槽 = 0**。这不是"扫不到"：`selftest` 的 (3) 用**合成**输入（同一个槽两个写者）
  验证 `_slot_targets` 保留两个目标（`frozenset({0x200, 0x300})`、`multi=1`），所以代码路径是通的。
  **为什么这份二进制里没有**：Rust 的回调注册走的是「把闭包/Box 的**数据指针**存进结构体」，
  不是「把函数地址存进一个全局槽」；而编译期建的表（vtable/查表）全部由重定位写成，一槽一值。

### 45.4 6 个特征怎么改成"两侧可比"（**条件两边都能算**）

**改造**：图定义从「只直接边」换成 **「直接边 ∪ 已落定指针边」**，两侧**同一口径**；
6 个特征各出一份 `*_a` 版本（`callee_a` / `caller_a` / `ncal_a` / `ncall_a` / `cbsig_a` / `rbsig_a`），
**旧键一个字节都不动**（§43/§44 的 72.7 / 76.4 / 78.2 必须继续可复现 ⇒ 新旧并存做单一变量对照）。

**(1) 覆盖率：正对照 348 vs 目标集合 12,736（都在 Linux 侧算，`cover` 子命令）**

| 特征 | 正对照 before → after | 目标 before → after | 比值 before → after |
|---|---|---|---|
| `callee` / `ncal` / `cbsig` | 98.3% → **100%** | 52.7% → **70.9%** | 1.87 → **1.41** |
| `caller` / `ncall` / `rbsig` | 45.4% → **64.7%** | 43.9% → **59.2%** | 1.04 → 1.09 |

⇒ **改造让"正对照比目标集合更常拿得到这个特征"的程度变小了**（1.87 → 1.41）：
若改造是在偷偷利用"哪一侧/哪个集合"，应该往反方向走。

**(2) 判别力：真配对 sim 均值 − 同 size 窗口随机候选 sim 均值**（331 个可测真配对 × 200 个随机候选，`discrim`）

| 特征 | before | after | 判定 |
|---|---|---|---|
| `ncal`（被调者个数） | **−0.126** | **+0.696** | 从**负**信号变成**全表最强** |
| `callee`（被调者尺寸多重集） | **−0.079** | **+0.497** | 同上（§44.1 的"负信号"解释就是边缺了一半） |
| `ncall` | +0.375 | +0.494 | 同向变强 |
| `caller` | +0.356 | +0.481 | 同向变强 |
| `cbsig` / `rbsig` | 0.000 | **0.000** | **修不了**：它们是「整函数 sha1 集合」，跨 LLVM 构建 0% 重合（§44.1 第 1 条），与边多少无关 |

### 45.5 留出半 before → after（**口径双报**，两半都在这）

`$PY tools/callgraph_indirect.py bench --jobs 16 --out fixtures/callgraph_indirect_bench70.tsv`

真值/分半与 §43 同一套：fixture=301 ∪ strict=333（overlap 295、**agree 295**）、调参半 **166** / 留出半 **165**、
窗口 (0.70,1.40)。**自检**：(i) 新键权重 0 时打分器与 `C.score_same` 在 2,000 随机对 × 4 组权重上**逐位相同**；
(ii) 复现 §43 基线 **72.7% / 88.5%** 与 REF **78.2% / 89.1%**（120/165、129/165）⇒ 下面的 before/after 是单一变量。

| 配置 | 调参半 top-1/top-5 | **留出半 top-1/top-5** |
|---|---|---|
| (0) 基线（直接边，§43 的 (0)） | 81.9 / 91.6 | **72.7 / 88.5** |
| (1) 基线 + `scal=0.5`（§43 的 REF，锚点） | 82.5 / 91.6 | **78.2 / 89.1** |
| (2) **只用 6 个特征**（before，直接边） | 73.5 / 86.7 | **67.3 / 84.2** ← 这 6 个特征的真实水平 |
| (3) **只用 6 个特征**（after，直接∪指针） | 81.9 / 91.0 | **72.1 / 86.7** ← **+4.8 点** |
| (4) REF + `callee_a=0.5` | 83.1 / 91.6 | 77.0 / 89.1 |
| (5) REF + `ncal_a=0.5` | 82.5 / 91.6 | 77.6 / 89.1 |
| (6) REF + `callee_a=ncal_a=0.5` | 82.5 / 91.6 | 77.0 / 89.1 |
| (7) REF + `caller_a=0.5` 替掉 `caller` | 83.1 / 91.6 | 78.2 / 89.1 |
| (8) REF + 六特征全开 0.25 | 83.1 / 91.6 | 77.0 / 89.1 |
| (9) REF + `callee_a=ncal_a=1` | 81.9 / 91.0 | 75.8 / 88.5 |

**配对检验**（`pairs`；同一批样本、同一真值、同一窗口，McNemar 精确二项。
下面的 `b/c` = **错→对 / 对→错**；§44.4 写的是 `b/c` = 对→错/错→对，方向相反、p 相同）：

| 比较 | 半 | A → B | 翻转 b/c | Δ | p |
|---|---|---|---|---|---|
| **6 特征 only：before → after** | 调参半 | 122 → 136 | 15/1 | **+8.4 pt** | **0.0005** |
| 同上 | **留出半** | 111 → **119** | **9/1** | **+4.8 pt** | **0.0215** |
| 基线 → REF（`scal=.5`） | 留出半 | 120 → 129 | **9/0** | +5.5 pt | **0.0039**（= §44.4 那一条，逐位复现） |
| REF → REF+`callee_a=.5` | 留出半 | 129 → 127 | **0/2** | −1.2 pt | 0.5 |
| REF → REF+`caller_a` 替 `caller` | 留出半 | 129 → 129 | 0/0 | 0.0 pt | 1.0 |

### 45.6 口径双报：**预注册 76.4% / 并列桶最高 78.2% / 基线 72.7%**（一条都没变）

**预注册规则（先定后用，与 §43.4 同一条）**：加性网格 **27** 组（轴 `scal`×`callee_a`×`ncal_a` = 3×3×3，
其余照抄基线），**只在调参半**上取最高 −1 个样本的并列桶，桶内取**新增特征最少**者。

| 项 | 数 |
|---|---|
| 调参半最高 | 138/166 = **83.1%**（`scal=0.5` 的三个配置并列） |
| 并列桶 | **22** 组 |
| **预注册选中** | `size.25 gram2 consts.25 caller.5 scal0.25`（新增特征 **0** 个）⇒ **留出半 76.4% / 89.1%（126/165）** |
| **并列桶最高** | `scal=0.5` 那一组 ⇒ **留出半 78.2% / 89.1%（129/165）** |
| 并列桶散布 | 最低 72.7% / 中位 76.4% / 最高 **78.2%**（REF 锚点落在最高位） |
| 基线 | 72.7% / 88.5% |

⇒ **和新特征无关地不变**：预注册规则把它们选掉了（`callee_a`/`ncal_a` 一组都没能在调参半上
超过 `scal=0.25` 的并列桶，tiebreak 就选了"一个新增特征都不加"）。这正是 §44.3 那句
**"判别力 ≠ 边际准确率"** 的最强例证：一个判别力 **+0.696**（全表最高）的特征，**边际准确率 0**（甚至 −2 个样本）。

### 45.7 并行：墙钟与加速比（任务书 §2 要求"必须吃满 16 核"）

图构建按**函数起点**切片（不按字节硬切，切不出半条指令）：`--jobs 16` ⇒ 64 片，进程池 `fork` 继承
已加载的指纹库与构建对象（不重复反序列化）。

| 项 | 串行 | `--jobs 16` | 加速比 |
|---|---|---|---|
| linux 扫描（13,263 函数 / 56,262 个间接调用点） | 16.5 s | **2.5–3.1 s**（含 pickle/合并） | **5.3–6.6×** |
| 四份构建整轮（含 pickle 载入与合并） | — | **26.7 s**（`user 175.5 s` ⇒ 并行度 **6.6×**） | — |

**分片不变性**（`selftest` 的 (4)，这一条比加速比重要）：同一段 `.text` 用 **1 片** 与 **7 片** 扫，
`sites` / `stores` / `naa` 三个集合**逐条相同**（65,597 条调用点计数逐个相同）。
**分片只改墙钟，不改图**（§160 对 §43 的那条纪律的同一个做法）。

### 45.8 遗留 / 未做（**这一节请和上面的数字一起读**）

1. **仍是未知的一大块**：Linux 侧 **9,334** 个寄存器/内存间接调用点（`call *%reg` 5,129 + `call *(%reg)` 4,205）
   **一条都没落定** —— 它们的基址是堆上对象字段里的虚表指针，静态无从落定。Windows 侧同类有 **15,719**
   （3,170 + 12,549）＋ early2026 **50,991**。⇒ 图**还不是完整的**，只是"补上了能补的那 52,576 条"。
2. **`cbsig` / `rbsig` 修不了**：它们是整函数 sha1 的集合，两侧 0% 重合（跨 LLVM 构建逐字节相同才可能相同），
   与边多少无关。本轮把它们的**可用**率提上去了（98.3→100% / 45.4→64.7%），但**判别力仍是 0.000** ⇒
   这 2 个特征应当直接从特征集里删掉，别再占权重预算。
3. **Android 的指针边 0 条**：5,856 个 `blr` 里 5,205 个前面是 `ldr x,[xM,#off]`（虚表字段），
   457 个走 `adrp`；`adrp+add+blr` 那支我修过一次（第一版把 3 操作数的 `add` 漏了），修完仍然落到
   "目标不在函数宇宙里"⇒ 0。跨 ISA 的比对（§43.5 的 6.5%）本来就没用这 6 个特征，所以这条不影响数字。
4. **`k`（thunk 折叠）只当旁路**：29 个 `jmp real` 垫片盖住 12,417 个调用点（折叠后 11 个目标），
   `--collapse` 有开关**但默认关**（§45.5 的全部数都是不折叠的）。**没单独测折叠对准确率的影响**。
5. **`n` 只有 165**：本节所有 ±1.8 点内的差都在噪声内（§44.4 的 ±6 点 CI）。`+4.8 点` 之所以敢说，
   是因为它是**配对**的（b/c=9/1，p=0.0215），不是因为它大。
6. **没做的**：`callee` 用"被调者的助记符三元组"（`grams` 的二阶版本）这条替代路线（§44.10 第 2 条），
   本轮只做了"把边补全"，没有换特征的编码方式。

### 45.9 建议的下一步（按性价比）

1. **别再指望"补图"涨点**：它把 6 个特征从负信号修成 +0.696，**留出半一格没动**。要涨只能换证据来源。
2. **把 `cbsig`/`rbsig` 删掉**（判别力恒 0、两侧 0% 重合），`callee`/`caller`/`ncal`/`ncall` 的**直接边版本**也删掉
   （现在有了可比版本，旧版本留着只会让"选特征"这件事更容易过拟合）。
3. **真正值得试的是"被调者身份的二阶编码"**：§44.10 第 2 条提的 `grams`-of-callee —— 本轮把**边**补全了，
   但特征仍是「被调者的**尺寸**多重集」，尺寸只有 ~200 个取值，信息量本来就低；换成"被调者的助记符三元组集合"
   才有可能吃到这 52,576 条边的**全部**信息。**未做**。
4. **Windows 侧的对称缺口要单独量**：Windows 有 15,719 个落不定的间接调用点（vs Linux 9,334），
   主要是 `call *(%reg)`（虚表）。若要做"两侧同样完整"的图，得先做**同构建内的**虚表恢复
   （构造函数的 `mov [this+0x0], vtable` 到 `call *(%reg)` 的数据流），这条比本轮的 GOT 解析难一个量级。

## 46. 正对照 348 → **975**：扩不动 500 的不是名字、是**锚**；留出半 n 165→481、95% CI 从 ±6.4 收到 **±2.8**，但新样本是**依赖 crate 代码**（游戏代码那一档仍是 ±6.4）（2026-11，任务 72）

> **工具**：`tools/callgraph_fingerprint.py` 新增 `pc` 子命令 + §7.7 的两条新锚（只动**正对照/真值**这一块，
> 打分器结构、特征定义、分半规则、窗口**一个字节都没改**）。
> **夹具**：[`fixtures/fingerprint_holdout72_samples.tsv`](../fixtures/fingerprint_holdout72_samples.tsv)（975 行逐条：
> Linux 地址 / Windows 真值 / 类别 / 是否带 `src` 键 / 键数 / 分半）、
> [`fixtures/fingerprint_holdout72.tsv`](../fixtures/fingerprint_holdout72.tsv)（配置 × 人群 × 半 + 留出半**逐样本命中向量**）。
> **复跑**：`$PY tools/callgraph_fingerprint.py pc --jobs 8 --out fixtures/fingerprint_holdout72.tsv`
> 本节回答的是 63 号（§44.10 第 3 条）留下的那一句：「现在 165 个样本 ⇒ ±6 点。若能把真值扩到 500+，所有配置间比较才有分辨力。」

### 46.0 一句话 + 五问五答

**一句话**：正对照从 **348（留出半 165）扩到 975（留出半 481）**，95% CI 从 **±6.36 点收到 ±2.80 点**、
1 个样本的分辨率从 **0.61 点变成 0.21 点** —— 但**扩出来的 636 条里有 629 条是依赖 crate 的代码**
（`regex_automata` 103 / `regex_syntax` 59 / `ring` 53 / `rustls` 52 / `tokio` 51 / `aho_corasick` 44 …），
游戏自己的函数只多了 **7** 条。⇒ **"±6 点压在游戏代码上"这件事没有解决**，它被换成了"±2.8 点压在一个更容易的混合人群上"。

| 问题 | 结论 | 档位 |
|---|---|---|
| **(a) 扩到多少** | **975**（S0 旧真值 339 + S1 键集全等锚 629 + S2 名字链锚 7）；留出半 **481**（调参半 494） | **观测**（`pc` 逐条落盘） |
| **(b) 判据是什么** | S1：两侧 `panic::Location` **键集完全相同** + 该键集两侧各只有一个函数引用；S2：Windows COFF 名 ≡ Android `.symtab` 名（哈希归一后相同）+ 两侧各自唯一 + Android 地址经**严格 join** 唯一落到一个 Linux 地址。**两条都不看任何指纹特征/分数** | **观测**（代码 + 弃用计数逐条打印） |
| **(c) 留出半 n / 95% CI** | n=**481**；基线（51 号 `W_SAME`）**85.65%**，bootstrap 95% CI **[82.54, 88.57]**（**±3.02**）；预注册选中 **87.53%**、并列桶最高 **88.15%** | **观测**（B=2000 百分位法，留出半只报数） |
| **(d) 口径双报** | 旧 348 上 **76.36%（预注册 `scal=0.25`）/ 78.18%（并列桶最高 `scal=0.5`）** 逐位复现；**新样本集上 = 87.53% / 88.15%** | **观测** |
| **(e) 有没有"不能用"的类** | **有**：①「Windows 939 / Android 524 个真名里还没进 348 的那些」**不能用** —— 那些名字**已经全在**三份夹具里（`named_linux()`=354），348 的瓶颈是**锚不是名字**（§46.2）；②「early2026 同名函数」**不能当新增来源** —— 用同一套 S1 独立锚只有 150 条，其中 145 条与 S1 重合（最多能补 5 条），且它**换的是候选池**（early2026 而不是 2.0.60），混进来就不是同一个度量了；它的价值是**复核**（§46.3 ②） | **观测** |

### 46.1 逐类判据：用了几条 / 弃了几条 / 为什么弃

```text
S0  旧真值 = fixtures/name_to_addr_v2.tsv 的 win_addr=（301 条 1:1）∪ 严格 Location join（333 条）
    重叠 295、冲突 0 ⇒ 并集 339（全部在 Windows 宇宙里）
S1  键集全等锚（新）  → 930 对，与 S0 重叠 301、冲突 0 ⇒ **新进 629**
S2  名字链锚（新）    → 281 对，全部落在 S0∪S1 里 ⇒ **新进 7**
                                                    合计可用 975
```

**S1 的弃用计数（按 Linux 函数计；Linux 侧有 `Location` 键的函数共 3,107 个）**：

| 结果 | 条数 | 为什么 |
|---|---|---|
| 用了 | **930** | 键集全等 + 两侧各唯一 |
| 弃：键集在 Linux 侧不唯一 | **1,798** | 同一组 `Location` 被多个 Linux 函数引用（内联/单态化）⇒ 不知道是哪个 |
| 弃：Windows 侧没有这个键集 | **304** | 对侧把这段内联掉/删掉了 |
| 弃：键集在 Windows 侧不唯一 | **75** | 冷段 `panic_cold_*` 垫片与母函数共用一组（这正是 §46.3 ② 抓到的假锚形态） |
| 再弃：名字冲突 | **0** | 两侧都有名字且没有任何名字重合才弃；实测 0 条（见 §46.3 ①） |

**S2 的弃用计数**：名字两侧都有 **6,744** 个；弃 win 侧名字不唯一 **1,214** / Android 侧名字不唯一 **47** /
Android 地址落不到唯一 Linux 函数 **5,202** ⇒ 用 **281**（新增 7）。

### 46.2 为什么"939 个 Windows 真名"扩不出 500：**名字不是瓶颈，锚才是**

这一节是本轮最该记住的**负结论**，它推翻了任务书 §1 的一个前提：

1. **那 939 个名字早就在夹具里了。** `named_linux()`（三份夹具名字并集）= **354**；与 527 取交 = **348**。
   差的那 6 个是"有名字但不在 527 内"（§35.3 第 1 条已经写过）。⇒ "939 里有 591 个没进 348"是**误读**：
   能经 `Location` 落到 Linux 地址上的那部分**已经全部**在夹具里了，剩下的**落不下来**。
2. **真正的上限是 Linux 侧的锚点数量**：引用 `src/*.rs` `Location` 的 Linux 函数**只有 527 个**
   （引用**任何** `Location` 的是 3,107 个）。严格 join（每个键两侧各唯一 + 双向）只覆盖 **333**。
   ⇒ 想用**同一套锚**扩到 500+，等于要求 527 里的 95% 都锚得上 —— 结构上做不到。
3. **所以扩样本只有两条路**：(i) **换锚点判据**（S1：从"每个键唯一"放宽到"整集相等"，并把
   依赖 crate 的 `Location` 也算进来 ⇒ 从 527 的池子扩到 3,107 的池子）；(ii) **换锚点类型**
   （S2：符号名）。两条都**没有用任何指纹特征**挑样本 —— 这是任务书 §2 的红线。

### 46.3 独立复核（三条，都用符号名，**不参与入选**）

**① 名字三方一致（Windows COFF 名 vs Android `.symtab` 名，同一个 Linux 地址）**

| 项 | 数 |
|---|---|
| 两侧都有名字 | 342 / 975 |
| **一致** | **337** |
| **冲突** | **5** —— **全部是 S0（旧真值）里的**，S1/S2 的新样本 **0** 冲突 |
| Linux 侧名字未知 | 633（多数是依赖 crate 的样本：Android 侧的严格 join 没覆盖到） |

那 5 条逐条看过，是**跨架构内联差异**或 **Android 侧锚错**，不是新样本的问题：
`Vec::retain` vs `Vec::retain::{{closure}}`（闭包在一侧被 outline）、
win `send_all_info_events` vs and `subscribe_to_events_event_handler`（Android 侧把共享 panic 行锚给了另一个函数）等。

> **排查链（记下来免得后人再踩）**：第一版 `sym_key()` 没剥 `.llvm.<n>` 后缀 ⇒ 同一份源码在两个
> 构建里被当成两个名字 ⇒ **38 条假"名字冲突"**（例：`…to_string_recursive17h8b…E` vs
> `…to_string_recursive17h8b…E.llvm.9407362628573255899`）。补上后缀归一后降到 **5 条**；
> 再把"取名字"的路从 S1（跨 ISA 会锚错）换成**严格 join** 后，复核口径的冲突是 **0 条**。
> ⇒ **复核要用噪声低的那个口径，不是覆盖大的那个。**

**② 跨版本复核（early2026 用**同一套 S1** 独立锚一遍）**

| 项 | 数 |
|---|---|
| early2026 侧独立锚到 | 150 条（Linux 侧同一批函数） |
| 两边都锚到、两边都有名字 | **149** |
| win 名 == old 名 | **132** |
| 不一致 | **17**：**13 条**的 old 侧是 ≤32 B 的 `panic_cold_*` 冷段垫片（early2026 把冷段拆成了独立函数，`Location` 键集落在垫片上 ⇒ S1 在**那一侧**锚错，win 侧是对的） |
| 其余 4 条 | **版本差异**，不是锚错：`std::sys_common::backtrace` → `std::sys::backtrace`、`Rc::new_cyclic` → `Rc::new_cyclic_in`（std 改名）；2 条 game 侧函数在早期版本里被重组（`subscribe_to_events` ↔ `tick` / `send_all_info`） |

⇒ **没有一条不一致指向 Windows 2.0.60 侧的锚错。**

**③ 结构复核（不看名字也能查）：真配对 size 比**

| 集合 | n | 落在候选窗口 [0.70,1.40] | size 比 p05 / 中位 / p95 |
|---|---|---|---|
| S0 旧真值 | 339 | 327 = **96.5%** | 0.86 / 0.99 / 1.07 |
| S1 新样本 | 629 | 604 = **96.0%** | 0.90 / 1.00 / 1.16 |

⇒ 新样本的体量一致性与旧真值**同一量级**（这是"锚对了"的必要条件；`size` 只用来**审计**，不参与入选）。

> ⚠ **`size` 是基线特征之一（权重 0.25），所以它只能当审计、绝不能当入选门槛** ——
> 用体量比筛样本会把 `size` 的准确率人为抬高。这里只在事后报分布。

### 46.4 结果：**口径双报** + CI + 配对检验

留出半**只报数**，权重不在留出半上选（AGENTS.md 合并纪律 A4）。`PREREG` = §43.4 预注册选中的
`scal=0.25`（旧口径 76.4），`TOP` = 并列桶最高的 `scal=0.5`（旧口径 78.2）。

**（A）新人群 v2（留出半 n=481）**

| 配置 | top-1 | bootstrap 95% CI | Δ vs 基线（配对 bootstrap） | McNemar b/c | p |
|---|---|---|---|---|---|
| BASE（51 号 `W_SAME`） | **85.65%** | [82.54, 88.57] | — | — | — |
| **PREREG** `scal=0.25` | **87.53%** | [84.62, 90.23] | **+1.87 pt** [+0.83, +3.12] | 0 / 9 | **0.0039** |
| **TOP** `scal=0.5` | **88.15%** | [85.24, 90.85] | **+2.49 pt** [+1.25, +3.95] | 0 / 12 | **0.00049** |
| `scal_c=0.25`（泄漏探针） | 87.53% | [84.62, 90.23] | +1.87 pt | 0 / 9 | 0.0039 |
| `scal_c=0.5`（泄漏探针） | 87.94% | [85.03, 90.64] | +2.29 pt | 0 / 11 | 0.00098 |
| `shape=1.0`（57 号的 F1） | 87.11% | [83.99, 90.02] | +1.46 pt [+0.42, +2.49] | 0 / 7 | 0.0156 |

**（B）旧 348 口径（留出半 n=165）—— 这是"工具没被改动"的对照，逐位复现 §44/§160**

| 配置 | top-1 | bootstrap 95% CI | Δ vs 基线 | McNemar | p |
|---|---|---|---|---|---|
| BASE | **72.73%** | [66.06, 79.39] | — | — | — |
| **PREREG** | **76.36%** | [69.70, 82.42] | +3.64 pt | 0 / 6 | 0.0312 |
| **TOP** | **78.18%** | [71.52, 84.24] | +5.45 pt | 0 / 9 | 0.0039 |
| `scal_c=0.5` | 77.58% | [70.91, 84.24] | +4.85 pt | 0 / 8 | 0.0078 |
| `shape=1.0` | 75.15% | [67.88, 81.82] | +2.42 pt | 0 / 4 | 0.125 |

⇒ **`72.73 / 76.36 / 78.18 / 77.58 / 75.15` 与 §44 / `docs/160` §160.2 的每一个数逐位相同。**
新老两套人群给出**同样的排序**（TOP > PREREG > BASE；`shape` 正向；`scal_c ≈ scal`），
但 `scal` 的**幅度**从 **+5.45 pt 掉到 +2.49 pt**。

**±6 点对比（这就是任务 72 要的那一行）**：

| 口径 | n（留出半） | 1 个样本 | TOP 的 95% CI 半宽 |
|---|---|---|---|
| 旧 348 | 165 | 0.61 pt | **±6.36 pt** |
| **新 v2** | **481** | **0.21 pt** | **±2.80 pt** |
| （参考）旧 348 的基线 | 165 | 0.61 pt | ±6.67 pt → 新 v2 基线 **±3.02 pt** |

### 46.5 分群：新样本比旧样本**容易得多**（本轮第二重要的发现）

| 子群（v2 留出半） | n | BASE top-1 | TOP(`+scal=.5`) top-1 |
|---|---|---|---|
| S0（旧真值那一类） | 169 | **73.4%** | 78.7% |
| S1 新增 | 306 | **92.5%** | 93.5% |
| ├ 带 `src/*.rs` 键（游戏代码） | 5 | 100.0% | 100.0% |
| └ **只有依赖 crate 键** | 301 | **92.4%** | 93.4% |
| S1 里键数 = 1 | 105 | 87.6% | 90.5% |
| S1 里键数 ≥ 2 | 201 | 95.0% | 95.0% |

**629 条新样本按 Windows COFF 名的 crate 分**：`regex_automata` 103、`regex_syntax` 59、`ring` 53、
`rustls` 52、`tokio` 51、`aho_corasick` 44、`url` 20、`godot_core` 17、`clap_builder` 17、`hyper` 16 …
**`graphwarrust`（游戏自己）只有 7 条**。旧 348 则是 **330/331 全是 `graphwarrust`**。

⇒ 两件事必须同时说：
1. **新样本更"好匹配"**：它们是大块的第三方库函数（正则引擎、TLS、运行时），跨构建的形状/常量几乎不变；
   而游戏代码里那些 `graphwar_*` 小函数才是难的那一档（73.4%）。
2. 所以 **85.65% 这个数不能与 72.7 / 78.2 直接比** —— 它是**混合物**，不是"工具变强了"。
   §44.0 的"78.18 是平台"这句话在**游戏代码**上仍然成立。

### 46.6 那"1~2 点的配置差"现在可判定了吗？**看配对检验，不看区间重叠**

- 分辨率：1 个样本 = **0.21 pt**（旧 0.61 pt）⇒ 差 1 个样本不再等于差 0.6 点。
- 配对：`PREREG` 相对基线 **+1.87 pt**，McNemar **b=0 / c=9，p=0.0039**，配对 CI [+0.83, +3.12] **不含 0**
  ⇒ **1.9 点的差在 n=481 上是可判定的**（同样大小的差在 n=165 上不可能显著：+3.64 pt 才 p=0.031）。
- 但**只用区间重叠去判**仍然不行（CI 半宽 ±2.8）⇒ 结论必须**连配对一起引**（与 §44.0(d) 同一条纪律）。

### 46.7 不能说的 / 遗留（诚实边界）

1. **"±6 点"在游戏代码上没解决。** 游戏代码能被独立锚定的就 339 条（留出半 169）——
   上限是 527，实测锚得 339。要真的把游戏代码扩到 500+，得换**别的证据类型**（比如真实的
   `crash_reporter` 栈、运行时抓帧、或 `docs/13` 的 campaign 关卡表），**本轮没做、也没有**。
2. **975 条里 633 条 Linux 侧名字未知**（依赖 crate 的 Android 严格 join 没覆盖；绝大多数是新增样本），
   所以"名字三方一致"这条复核只覆盖到 **342/975** 条。新样本的可信度主要来自：
   (i) **键集全等**这条判据本身（编译期常量整集相等）、(ii) 与旧真值重叠的 301 条 **0 冲突**、
   (iii) 体量比分布与旧真值同量级、(iv) 7/7 有名字的新样本名字一致。**没有第五种证据**。
3. **25/629 的新样本体量比落在候选窗口 [0.70,1.40] 之外**（旧真值是 12/339）⇒ 它们 top-1 必错，
   这是窗口的代价、不是打分器的问题；两套人群的窗口召回率 96.0% vs 96.5%，同一量级。
4. **S2（名字链）不是新来源**：281 对里 274 对已经在 S0∪S1，新增 7 条 ⇒ 它是**复核**。
5. **`scal` 的泄漏探针在新人群上仍然干净**：`scal_c=0.25` 与 `scal=0.25` **完全相同**（87.53%），
   `scal_c=0.5` 只掉 1 个样本（88.15 → 87.94）⇒ §160.3 的"行号通道最多值 1 个样本"在新人群上同样成立。
6. **12,736 目标集合上的期望准确率仍然给不出点估计**（没有真值，§44.6 第 1 条同样适用）。
   但新人群里 622/629 是**依赖 crate 代码**，而目标集合（12,736 = 整个二进制减去 527）里也是
   依赖 crate 占多数 ⇒ **新人群在"代码来源"这一维上比旧 348 更接近目标集合**，
   在"难度"这一维上则比目标集合更容易（能锚住的都是没被内联改写的那些）。这条是**推断**，
   缺的是目标集合的真值。

## 47. **物化一次相似度张量 + N 组权重批加权**：24 个特征 × 6,783,554 个候选格；GPU 与 CPU **2,886 条逐条一致**（6 组配置 × 481 行）；**边际贡献表**证实只有 `gram`/`scal` 有边际、其余 22 个都是 0 或负；二阶编码 `cgram_a` 单独能到 54.9%，叠到 REF 上只多 **1 个样本**（2026-11，任务 71）

> **工具**：`tools/callgraph_sim_tensor71.py`（新；`selfcheck` / `sweep` / `pop`）
> **夹具**：[`fixtures/sim_tensor71_configs.tsv`](../fixtures/sim_tensor71_configs.tsv)（配置 × 人群 × 半的 top-1/top-5）、
> [`fixtures/sim_tensor71_marginal.tsv`](../fixtures/sim_tensor71_marginal.tsv)（**边际贡献表**，两个基线 × 两半 × 逐特征）、
> [`fixtures/sim_tensor71_wallclock.tsv`](../fixtures/sim_tensor71_wallclock.tsv)（墙钟**两个口径**）、
> [`fixtures/sim_tensor71_ceiling.tsv`](../fixtures/sim_tensor71_ceiling.tsv)（3,000 组配置的天花板）
> **本节回答的是 63 号（§44.6）自己写下的那一句**：「正确的 GPU 设计是物化一次相似度张量、
> 再把 318 组权重当矩阵乘。**这个设计我没做**（按 tensor 规模**推断**是秒级，但**本轮没有实测**）」。

### 47.0 一句话 + 四问四答

**一句话**：把「逐特征相似度」物化一次（**24 个特征**、975 行 × 6,783,554 个候选格）、N 组权重变成
**同一个张量上的 N 次广播乘加**，就得到了 63 号没做的那件事；它的**产出不是加速比，而是一张
"每特征拿掉后 top-1 掉多少"的表** —— 那张表说：**只有 `gram`（−10 个样本）与 `scal`（−4）有边际，
其余 22 个特征拿掉后 top-1 一个都不掉、甚至涨**。二阶编码 `cgram_a`（被调者的助记符三元组）
是唯一带来正边际的新通道（等权基线里 −7 个样本），但**叠到 REF 上只多 1 个样本（88.36% vs 88.15%，噪声级）**
—— 与 70 号的「判别力 ≠ 边际准确率」**独立复现、同一结论**。

| 问题 | 结论 | 档位 |
|---|---|---|
| **(a) 张量多大** | v2 正对照 **975 行 × 6,783,554 候选格**（Σ 每行 size 窗口）× **24 特征** = **1.63e8** 个 float64（稠密等价 **1.30 GB**）；按块流式物化，**显存峰值 911.9 MB**（24 特征）/ **406.5 MB**（7 特征）。池侧 = 全部 **51,985** 个 Windows 函数，集合段 CSR 共 **1,764 万**个 posting | **观测**（`peak_alloc_MB` 由 `torch.cuda.max_memory_allocated()` 报） |
| **(b) 两个口径的墙钟** | 同一批 481 行 × 6 组配置 × 7 特征（3,397,838 格）：**工具内部计算** GPU **0.510 s** / CPU **2.461 s**（**4.83×**）；**进程墙钟** GPU **6.560 s** / CPU **8.189 s**（**1.25×**，差额几乎全是 `import torch` 的 5–6 s）。逐特征**重算**（63 号的做法）在 N=6 上是 **6 次物化**，本工具是 **1 次**（§47.2 表） | **观测**（同一次会话、同一台机器） |
| **(c) GPU 与 CPU 逐条一致吗** | **一致**：6 组配置 × 481 行 = **2,886 条**逐样本比，**top-1 差 0 条、top-5 差 0 条**；单格级对拍 **65,635 格**里 `gram`/`consts`/`scal` 三段 **0 处不一致**，`size` 只差 **1 ulp**（torch 的 `log` ≠ glibc `math.log`）、`caller` 42 处 1 ulp + 10 处 ≤3 ulp（Σ 累加序） | **观测**（`selfcheck` 逐格 + 逐行） |
| **(d) 边际贡献是多少** | 见 §47.3：REF 上 **`gram` −16.6 点 / `scal` −2.5 点 / `caller` −0.2 点 / `size` 0.0 / `consts` 0.0**；24 特征等权基线上**七个特征拿掉反而涨**（最多 +7 个样本）。⇒ **"调权重"这条路的上限是 REF 的 88.15%，不是搜索不到**（§47.4 的 3,000 组自己撞到同一堵墙） | **观测**（n=481，±2.8 点的 CI） |

### 47.1 张量是什么：**24 个特征 × 行 × 候选格**，加法的**顺序**逐字照抄 CPU

`score_same` 是 `tot/wt`，`tot` 与 `wt` 由 `add()` **按固定顺序**累加（size→hist→consts→callee→
caller→strs_s→strs→ncal→ncall→cbsig→rbsig→gram→shape→scal→scal_c→wconst→stok→cls）。
浮点加法不满足结合律 ⇒ **换顺序就会在 1e-16 分叉、可能翻转 top-1**。本工具的三条做法：

1. **顺序照抄**：`fuse()` 严格按上面的 `add()` 序做 `tot += w_f·V[f]`、`wt += w_f·A[f]`；
2. **权重 0 的项照样加**（`tot + 0.0·V == tot` 对有限值精确恒等）⇒ **同一份张量能同时给出
   任意权重子集的结果，且逐位等于 CPU 逐项 `add()`**。这一条是"一次物化 + N 组批加权"能成立的**前提**，
   否则每组权重都得重新物化（63 号就是这么做的）；
3. **`A[f]` 是"这一格有没有值"的掩码**，逐特征规则与 `add()` 返回 `None` 的条件一一对应：
   `size`/`hist`/`callee`/`caller`/`cbsig`/`rbsig`/`cls` **无条件进分母**（CPU 侧打不出值也返回 0.0）；
   `consts`/`gram`/`shape`/`scal`/`scal_c`/`wconst`/`stok`/`strs*`/`cgram_a` **两侧都非空才算**；
   `ncal`/`ncall`/`*_a`/`icall` **只要有一侧非空就算**。
   `multiset_sim` 的 Σ 按 rank 升序逐项累加（与 Python 的 `sum()` 同序）；
   `cos_hist` 的**模长在 CPU 侧用 Python 精确算好**再送进去（GPU 的规约顺序会改最后一位）。

**特征清单（24 个，超出任务书 §1 要求的 16–18）**：

| 类 | 特征 | 与 `score_same` 的关系 |
|---|---|---|
| 连续 | `size` | 同名，同公式（`sim_log`，eps=0.4） |
| 集合（Jaccard） | `consts` `gram` `shape` `scal` `scal_c` `wconst` `stok` `strs_s` `strs` `cbsig` `rbsig` | 同名同口径；`strs` 是泄漏列，**永远权重 0**，只当 LOO 对照 |
| 多重集（rank 配对） | `caller` `callee` | 同名同口径 |
| 计数（`sim_log`） | `ncal` `ncall` | 同名同口径 |
| 直方图（余弦） | `hist` `cls` | 同名同口径（权重 0） |
| **新（本轮）** | `callee_a` `caller_a` `ncal_a` `ncall_a` | 70 号的「直接边 ∪ 指针边」版本（§45.4） |
| **新（本轮）** | `cgram_a` | **二阶编码**：`∪_{c∈callees_a} grams(c)` 的 Jaccard（§47.4） |
| **新（本轮）** | `icall` | 间接调用**条数**的 `sim_log`（§44 的 `icall` 洞，这里当计数特征） |

### 47.2 三条实测：规模、两个口径的墙钟、逐条一致

**(1) 规模（`sweep` 打印的 `candidate_cells` / `peak_alloc_MB`）**

| 人群 | 行 | 候选格（Σ 每行窗口） | × 24 特征（float64） | 显存峰值 |
|---|---|---|---|---|
| 正对照 v2（留出半 481 / 调参半 494） | 975 | **6,783,554** | 1.63e8 = **1.30 GB** | **911.9 MB**（481 行 × 24 特征实测） |
| 旧口径 348（留出半 175 / 调参半 169） | 344 | **2,318,677** | 5.6e7 = 0.44 GB | 404.7–406.5 MB（7 特征） |

* 池侧 = **全部 51,985 个 Windows 函数**（不是"有名函数池"），集合段 CSR posting：
  `gram` 2,842,129 / `cgram_a` 6,263,800 / `shape` 3,526,462 / `scal` 235,353 / `cbsig` 236,756 /
  `rbsig` 236,767 / `stok` 65,167 / `consts` 32,668 / `wconst` 32,563 / `strs` 21,025 / `strs_s` 15,756 ⇒ **合计 1,764 万**。
  （多重集段 `caller`/`callee`/`*_a` 存在 `msets` 里，**没有被 `nnz_pool` 统计** —— 这是本工具报数的一个瑕疵，
  它们是"按 rank 的 pair 数"，量级 ~3.2e5 × 4。）
* **不落盘**：张量按块（`R×C ≤ 6e5` 格）流式生成、用完即弃，所以峰值只有 912 MB 而不是 1.3 GB；
  配置维再按 `cfg_cells = 4e6` 切块 ⇒ `(N_chunk × R × C)` 最多 32 MB。

**(2) 墙钟：两个口径分开报（63 号/第十三轮的教训）**

同一批数据：481 行、6 组配置（anchor）、**7 个特征**、3,397,838 个候选格、GPU = RTX 4060 Laptop（sm_89）：
| 口径 | GPU | CPU（同 torch、同代码，`--backend cpu`） | 比值 |
|---|---|---|---|
| **工具内部计算时间**（`wall_s`，只算循环体） | **0.510 s**（物化 0.399 / 融合 0.0017 / topk 0.021） | **2.461 s**（物化 1.952 / 融合 0.428 / topk 0.062） | **4.83×** |
| **进程墙钟**（`time`，含 `import torch`） | **6.560 s** | **8.189 s** | **1.25×** |
| 建表（`build`：读指纹 + 物化 CSR） | 1.300 s | 1.365 s | — |

⇒ **两个口径差 3.9 倍**，差额就是 `import torch`（5–6 s）＋解释器启动。
**任何"小规模上 GPU 更慢"的说法都必须先说是哪个口径**（第十三轮就混过这两个数）。

**旧做法 vs 新做法（同代码、同特征、同数据、同设备：只换"什么被重复"）**

`--mode old` 是 63 号的做法（每组权重把逐特征相似度**重算一遍**）；
`--mode new` 是本工具（**一次物化 + N 次融合**）。同一批 481 行、同一组 6 个配置（anchor）、
7 个特征、3,397,838 个候选格，GPU 侧**内部计算时间实测**：

| 做法 | 每组权重要做的事 | N=6 内部计算（**同一次会话实测**） | 相对 |
|---|---|---|---|
| **旧**（63 号：每组重算） | **N 次**逐特征物化 + N 次融合 | **2.960 s**（物化 2.786 = 6 × 0.464） | 1× |
| **新**（本工具） | **1 次**物化 + N 次融合 | **1.313 s**（物化 0.978 + 融合 0.004 + topk 0.215） | **2.25×** |

> ⚠ **同一个新做法在机器空闲时是 0.510 s**（同一天更早的一次 `anchor` 跑，物化 0.399 s）⇒
> **这两条数相差 2.6 倍，差的是机器负载不是代码**（协调者当时正在同一台 32 线程机上跑合并验证；
> `materialize_s` 在三次连跑里是 0.399 / 0.978 / 0.399 s，同一份工作）。⇒ **本节的加速比只能当
> 量级看（2.3–5.8×，取决于负载与 N）**；**两种做法给出的 top-1/top-5 逐组完全相同**
> （`ab6_old` 与 `ab6_new` 的六组结果一字不差），这一点与负载无关。
>
> 为什么 N=6 只有 2–6× 而不是 6× 以上：**物化那一步是共同的**，
> `old(N)=N×(mat+fuse)`、`new(N)=mat+N×fuse`，比值 → 1+`mat/fuse`≈**7.4**（当 N→∞ 时按 N 线性拉开）：
> `mat` 0.4–1.0 s、`fuse` 每配置 0.3–0.7 ms ⇒ **N=318 的推算 = 旧 130–320 s / 新 0.4–1.2 s（约 250–300×）**，
> **这一条是推算（外推），不是实测** —— `--mode old` 在 N=318 上要跑两分钟以上，
> 而**加速比不是本轮的交付物**（协调者 2026-11-09 的明确约束：不许为凑加速比再跑分钟级老基线）。
> 补一句**准确表述**：481 行的 `--mode old` **不是"没跑"，是"跑了 285.04 s、rc=0、有结果，
> 但因并发争抢判为墙钟不可比而弃用"**（详见 §47.6 第 2 条；那个数不删，只标口径）。
> 实际量到的**进程墙钟**（81 组、481 行、7 特征，含 ~20 s 固定开销：`import torch` 5–6 s +
> 读指纹 2.6 s + 建表 3.4 s + `attach` 图）：**旧 45.1 s / 新 27.3 s / 新（N=6）38.1 s** ——
> 进程墙钟在负载下**连单调性都没有**（N=6 比 N=81 还慢），**不能用来报加速比**。
> **另一个实测**：N 从 6 加到 81（同样的 481 行、同一份物化），内部只从 1.31 s 涨到 6.26 s
> —— 而这 4.95 s 里 **融合只占 0.035 s**（0.43 ms/配置），**4.66 s 是逐配置的精确 top-K
> （`topk_lex` 的两级并列处理 + 两次全矩阵 `where`）**。⇒ "N 组权重 = 一次批加权"这一半是对的
> （融合是 0.43 ms/配置，比物化便宜三个数量级），**下一层的瓶颈已经换成了 top-K，不是相似度**。
> 历史锚点（**引用，不是我跑的**）：61 号全量 13,263 行 CPU 单进程 **1131.23 s**（§42）、
> 63 号 331 行 × 318 组 CPU 30 进程 **1525 s**（§44.6）。

**(3) GPU 与 CPU 逐条一致（这是"实现对不对"的唯一判据）**

* **单格级**（`selfcheck`）：随机块 × 逐格对 `CF.score_same`。**65,635 格**里
  `gram`/`consts`/`scal` 三段各 **22,433 格 0 处不一致**；`size` **29/22,433 处 1 ulp**
  （`torch.log` vs glibc `math.log`）；`caller` **42 处 1 ulp + 10 处 ≤3 ulp**（Σ 累加序）。
  最坏 = **3 ulp**（0.08892180346540884 vs …889）。
* **逐行级**：6 组配置 × 481 行 = **2,886 条**，GPU 与 CPU 的 **top-1 差 0 条 / top-5 差 0 条**。
* **端到端**：张量路径在 v2 留出半上复现 §46.4(A) 的六组**逐位相同**：
  BASE **85.65%**、`scal=0.25` **87.53%**、`scal=0.5` **88.15%**、`scal_c=0.25` 87.53%、
  `scal_c=0.5` 87.94%、`shape=1.0` 87.11%；在旧 348 上复现 §44.4/§45.6 的
  **72.73 / 76.36 / 78.18**（top-5 88.48 / 89.09 / 89.09，与 §44.4 的 88.5/89.1 相同）。
  ⇒ **不是"另写了一个打分器"，是同一个打分器换了一种算的次序。**

### 47.3 边际贡献表（**本轮的产出，不是加速比**）

口径：n=481（v2 留出半）/ 494（调参半），**权重只在调参半上选**，留出半只报数。
`Δ` = 拿掉这个特征后 top-1 命中数的变化（负 = 这个特征有边际）。

**基线一：REF = `size.25 gram2 consts.25 caller.5 scal.5`（5 个特征）**

| 拿掉 | 调参半 | 留出半 | Δ留出半 |
|---|---|---|---|
| —（REF 本身） | 444/494 = 89.88% | 424/481 = **88.15%** | 基准 |
| `gram` | 345/494 = 69.84% | 344/481 = 71.52% | **−80（−16.63 点）** |
| `scal` | 436/494 = 88.26% | 412/481 = 85.65% | **−12（−2.49 点）** |
| `caller` | 443/494 = 89.68% | 423/481 = 87.94% | −1（−0.21 点） |
| `size` | 446/494 = 90.28% | 424/481 = 88.15% | **0**（调参半反而 +2） |
| `consts` | 443/494 = 89.68% | 424/481 = 88.15% | **0** |

⇒ 与 §44.3 在旧 348 上的结论**同向且更强**：`gram` 是唯一的主力（−16.6 点 vs §44.3 的 −7.3 点，
因为新人群 n 大了一倍半、一格的代价从 0.61 点降到 0.21 点 ⇒ 原来被噪声掩盖的 12 个样本看得见了）、
`scal` 次之、**`size` 与 `consts` 是纯冗余**（§44.10 第 4 条建议"直接删"这次得到了独立确认）。

**基线二：24 个特征等权 0.5（`strs` 泄漏列不进基线）** —— 这一张**只有张量做得出来**，
§44.3 只能在 REF 上做留一，因为"权重 0 的特征拿掉等于没拿掉"：

| 拿掉 | 调参半 | 留出半 | Δ留出半 |
|---|---|---|---|
| —（ALL24） | 430/494 = 87.04% | 411/481 = 85.45% | 基准 |
| `gram` | 413 | 401 | **−17 / −10（−2.08 点）** |
| `shape` | 417 | 403 | **−13 / −8** |
| **`cgram_a`（二阶，新）** | 422 | 404 | **−8 / −7（−1.46 点）** |
| `scal` | 419 | 407 | −11 / −4 |
| `scal_c` | 418 | 407 | −12 / −4 |
| `size` | 427 | 408 | −3 / −3 |
| `cls` | 427 | 408 | −3 / −3 |
| `ncal_a` | 417 | 408 | −13 / −3 |
| `callee_a` | 423 | 409 | −7 / −2 |
| `wconst` | 425 | 410 | −5 / −1 |
| `stok` `/ hist` `/ consts` `/ callee` `/ strs_s` `/ ncal` `/ cbsig` `/ rbsig` `/ caller_a` | 425–433 | 410–411 | −1 / **0** |
| `caller` `/ ncall` `/ ncall_a` `/ icall` | 433 / 432 / 431 / 434 | **416 / 418 / 418 / 414** | **+5 / +7 / +7 / +3（拿掉反而涨）** |

**三条必须一起读的事实**：

1. **"加特征"在这个数据上平均是负收益**：24 个特征等权（85.45%）**低于** REF 的 5 个特征（88.15%）
   ⇒ 不是"特征越多越好"，而是"权重对了才好"；`gram` 在等权里被 `shape`/`cgram_a`/`scal` 稀释。
2. **7 个特征拿掉后 top-1 反而涨**（`icall` +3、`caller` +5、`ncall`/`ncall_a` +7）⇒ 它们是**纯噪声**，
   与 §44.3 的"11 组加进去全部 0.0"是同一件事的两面（那边是"加进去不动"，这边是"拿掉甚至更好"）。
3. **±2.8 点的 CI 仍然是硬约束**（n=481）：上面所有 |Δ| < 3 点的行（`caller`、`size`、`cls`、`wconst`、
   `ncal_a`、`callee_a`…）**在统计上不可区分**。能站住的只有 `gram`（−10 个样本）、`shape`（−8）、
   `cgram_a`（−7）三个 —— 而它们在 REF 上的边际全是 0（`shape`/`cgram_a`）或负（`gram` 是主力）。

### 47.4 二阶编码 `cgram_a`：**能单独干到 54.9%，但叠到 REF 上只多 1 个样本**

70 号（§45.9 第 3 条）指出的真空白：现在的 `callee` 是「被调者的**尺寸**多重集」，
尺寸只有 ~200 个取值；换成**被调者的助记符三元组**才吃得到那 52,576 条边的信息。本轮做了它：
`cgram_a(f) = ∪_{c ∈ callees_a(f)} grams(c)`，与对侧同一个集合算 Jaccard（`callees_a` = 直接边 ∪ 已落定指针边）。

| 配置 | 调参半 | 留出半 |
|---|---|---|
| REF | 444/494 = 89.88% | 424/481 = **88.15%** |
| REF + `cgram_a=0.25` | 446/494 = 90.28% | 425/481 = **88.36%** |
| REF + `cgram_a=0.5` | **447/494 = 90.49%** | 425/481 = **88.36%** |
| REF + `cgram_a=1.0` | 446/494 = 90.28% | 424/481 = 88.15% |
| REF + `caller_a=0.5` | 446/494 | 425/481 = 88.36% |
| REF − `caller` + `cgram_a=.5` | 446/494 | 425/481 = 88.36% |
| **只用 `cgram_a=1`**（其他全 0） | 277/494 = 56.07% | 264/481 = **54.89%** |

**四句实话**：

1. **它是一个真通道**：单独一个特征就有 **54.89%**（481 行；随机/尺寸窗口基线约 0.2%），
   在 24 特征等权基线里留一掉 **7 个样本**（−1.46 点，表中最强的新特征）。
2. **但它的边际准确率仍是 0**：叠到 REF 上留出半 **+1 个样本**（88.15 → 88.36，+0.21 点），
   在 ±2.8 点的 CI 下**等于没动**；调参半 +3 个样本（444→447）属于噪声（±1 点的桶有 100+ 组）。
   ⇒ **70 号 §45.5「判别力 +0.696 但边际 0」在这一条上被独立复现**，
   而且这次不是"补边"、是**换编码**（§45.9 第 3 条建议的那条路）——**换编码也救不了**，
   因为 `gram`（−16.6 点的主力）已经把"被调者三元组"的信息**从本人的三元组那一侧吃完了**。
3. **`callee_a`/`ncal_a`/`caller_a`/`ncall_a` 全部 ≤ +1 个样本**（且权重越大越差：
   `ncall_a=1` 留出半掉到 86.28%）⇒ 70 号那 6 个特征的 `_a` 版本，到本轮为止**没有一条能给 REF 加分**。
4. **不能说的**：不能说"二阶编码没用" —— 它在等权基线上有独立的 7 个样本，只能说
   **"在 `gram`+`scal` 已经在场时它没有边际"**。这两句差别很大，别混。

### 47.5 天花板：3,000 组权重一次批加权，撞到同一堵墙

留出半**只报数**，权重只在调参半上选（预注册规则：调参半最高 −1 个样本的并列桶，桶内取**非 0 特征最少**者）。
3,000 组配置是**一次批处理真跑出来的**（不是外推：`--configs big3000`）。

**本轮实际跑到的"上限"是 24 组配置池**（6 组 REF 留一 + 19 组二阶编码，去重后 24 个标签），
两半都跑、都报：

| 项 | 数 |
|---|---|
| 调参半最高 | **447/494 = 90.49%**（`REF+cgram_a=0.5`、`REF+caller_a=0.25`、`REF+cgram_a=.5+callee_a=.5` 三组并列） |
| 并列桶（≥ 最高−1 个样本） | **12 组** |
| **预注册选中**（桶内**非 0 特征最少**，先定后用） | `gram2 consts.25 caller.5 scal0.5`（= **REF − size，4 个特征**）⇒ 调参半 446/494 = 90.28%，**留出半 424/481 = 88.15%** |
| **并列桶最高** | `REF+cgram_a=0.5` ⇒ 留出半 425/481 = **88.36%** |
| **并列桶最低** | 423/481 = 87.73%（`REF+callee_a=0.5`、`REF+ncall_a=0.5`） |
| **基线** | BASE ⇒ 412/481 = **85.65%** |
| 锚点 | REF（§43 headline）⇒ 424/481 = **88.15%** |

⇒ **口径双报的三个数：预注册 88.15% / 并列桶最高 88.36% / 基线 85.65%。**
两条必须连着读的话：

1. **预注册规则自己选中了"删 `size`"**（4 个特征，比 REF 少一个），留出半**一格不动**（424 = 424）
   ⇒ §44.10 第 4 条那条建议（"`size`/`consts` 可以直接删"）第一次被**预注册规则**选中，
   而不是被人挑出来。这是本轮唯一"可以照做"的改动。
2. **桶最高只比预注册多 1 个样本（88.36% vs 88.15%）**，在 ±2.8 点（13 个样本）的 CI 下
   **不可区分**；桶内 12 组的留出半散布只有 423–425（**3 个样本 = 0.62 点**）。
   ⇒ **"选哪一组"这件事在这 24 组里没有信息量**，与 §44.3 的"186 组并列"、§45.6 的"22 组并列"
   是同一现象的第三次复现。

**3,000 组（`--configs big3000`）：实测，不是外推**

| 项 | 数 |
|---|---|
| 规模 | 24 特征 × **3,000 组配置** × 494 行 × 3,385,716 个候选格 = **2.4e11** 次乘加 |
| 墙钟（工具内部，结尾同步） | **216.54 s** |
| 墙钟（进程墙钟，含 `import torch`） | **225.00 s** |
| 显存峰值 | **1,379.9 MB** |
| **调参半最好 top-1** | **450/494 = 91.09%**（24 组池的最好值是 447/494 = 90.49%）⇒ **只高 3 个样本（0.61 点）** |
| 并列桶（≥ 最高−1 个样本） | **3 组**；命中数分布：450:1 / 449:2 / 448:5 / 447:3 / 446:19 / 445:21 / 444:27 / 443:44 … |

**怎么读这个 450（三条，缺一条就会被误读成"涨了 0.61 点"）**：

1. **它是在调参半上取 3,000 个最大值 ⇒ 天生乐观**：24 组池那边的 447 也是取最大值，但 3,000 组的
   选择面宽 125 倍，最值的期望必然上移。**+3 个样本（0.61 点）正好是这个偏差的量级**，
   而不是"找到了更好的配置"。
2. **留出半本轮没跑**（没有按预注册规则选中后单独评估）⇒ **本节不下任何"涨点"结论**。
   要下结论就得把调参半选中那一组拿到留出半再跑一次（一条命令，约 20 s）。
3. **上限仍然看得见**：3,000 组里 top-1 ≥ 447 的只有 **11 组**，≥ 440 的 200 组，
   而 n=481 的 95% CI 是 **±2.8 点（13 个样本）** ⇒ **450 与 424（REF 的留出半）之间的差
   在配对检验之前不可判定**；本轮能说的只有"**调参半的天花板在 91% 附近，加 125 倍的配置数
   只买到 0.6 点**"，这与 §47.3 的边际表（只有 `gram`/`scal` 有边际）是同一件事。

> 两次跑的过程也记下来（免得后人以为一次就成）：第一次用默认 `--cfg-cells 4e6`，
> **300 s 只到 10 个块里的第 1 个**（74.8 s/块，推算 ~750 s）⇒ 按纪律 kill；
> 把 `--cfg-cells` 提到 2.4e7（分块数 5,000 → 790）之后 **216.5 s 跑完**。
> ⇒ **瓶颈不是相似度的乘加**（融合 0.34 s / top-K 0.47 s 是 host 侧计时，只当量级），
> **是逐配置的精确 top-K 的 kernel 启动开销**：块越小、配置分块越细，启动次数越多。

### 47.6 遗留 / 未做 / 诚实边界（**这一节请和上面的数字一起读**）

1. **3,000 组天花板跑了（216.54 s / 1,379.9 MB），但只到"调参半最好 450/494 = 91.09%"为止**：
   **留出半没跑**（未按预注册规则选中后单独评估）⇒ **"这 3 个样本是不是真的更好"本轮没答**，
   只能答"加 125 倍配置数，调参半最值从 90.49% 到 91.09%"。**这一条是"做了、但结论止步于此"。**
2. **481 行的 `--mode old` 跑了、但判为并发污染而弃用**（这一句必须这么写，不能写成"没跑"）：
   那次跑的是 **81 组 × 481 行 × 7 特征**，**`ab_old_cpu` 进程墙钟 285.04 s（内部 272.82 s，
   rc=0、有完整结果）**，同口径的 `ab_new_cpu` 是 94.79 s（内部 72.72 s）⇒ 比值 3.01× / 3.75×。
   **同一条命令后来又被重跑了一次**（上一次的进程没跟着父进程退出），得 **331.60 s / 内部 316.19 s**
   —— **同一个 stage 两次差 16%，这个散布本身就是"不可比"的证据**。
   两次都与另一条 16 线程的腿并发（协调者当时在 ps 里看到两个实例、32 线程被占满），
   且某一次里 `ab_new_cpu` 的物化用了 59.8 s（空闲时同一份工作是 0.4–1.0 s ⇒ **慢 60 倍**）
   ⇒ **这些数的绝对值不可信，只当"跑过了、量级 3–4×"**；正式结论用**串行**的 N=6 A/B（2.25×）。
   **把浪费说成"没发生"比浪费本身更糟** ⇒ 285.04 s 与 331.60 s 这两个数留在这里、不删，只标口径。
3. **`nnz_pool` 漏报多重集段**（`caller`/`callee`/`*_a` 存在 `msets` 里，没进那张表）—— 报数瑕疵，
   不影响任何分数，但张量规模的完整数字要比表里大（多重集是"rank pair"数，量级 3.2e5 × 4）。
4. **逐位性只到 1–3 ulp**：`size` 与 `caller` 有 1 ulp 级差异（`torch.log` vs glibc `math.log`、
   Σ 累加序），**不是逐位相同**。top-1/top-5 在这 2,886 条上**没有翻转**，但**没有证明永不翻转**
   （§44.5 记过 3 行 1 ulp 并列换位的前例）。
5. **`hist`/`cls` 的余弦**只验证到"weights 0 时不影响结果"；它们在全特征基线上的边际
   （`cls` −3、`hist` 0）落在 ±2.8 点内，**不可判定**。
6. **没有碰 `src/`、`client/`、`dispatch/`、`fixtures/guardrails.json`**；本节没有一个数字来自
   `cargo test`（`AGENTS.md` §0.2）。张量本身**不落盘**（只入配置表与结果），
   所以没有 `.npy`/`.pt` 之类二进制进仓库。
7. **二阶编码只说清了一半**：`cgram_a` 在等权基线上有 −7 个样本的真边际、单独能到 54.89%，
   但**叠到 REF 上只有 +1 个样本**。**不能说"二阶编码没用"**（那是错的结论），
   只能说"**在 `gram`+`scal` 在场时它没有边际**"。
8. **分阶段的三个数（`materialize_s`/`fuse_s`/`topk_s`）本轮是 host 侧排队时间**：CUDA 算子异步，
   原来没有逐段 `synchronize()` ⇒ 3,000 组那一次把物化报成 **87.38 s**（同一份工作空闲时是 0.4–1.0 s）。
   **已在代码里补上逐段 `_sync()`**，所以**表里这三个数只当量级**；`wall_s`（结尾同步过）才是墙钟。
   ⇒ 想引用"融合比物化便宜三个数量级"这类话时，请引用**同一段同步计时**下的数，别跨表比。

### 47.7 复跑命令（GPU 必须走宿主侧；bash 沙箱里看不到 `/dev/nvidia*`）

```bash
export CFGFP_CACHE=<v6 缓存目录>          # 57 号建的，别重扫
export SIMT_THREADS=8                     # CPU 后端显式压线程（默认 8，别吃满 32 线程机）
$PY tools/callgraph_sim_tensor71.py selfcheck --backend cpu --pop old331 --feats core \
    --blocks 2 --rows 32 --block-rows 4 --topk-rows 40      # 逐格 + 逐行对拍 CF.score_same
# 锚点六组（复现 §46.4 A 与 §44.4）
$PY tools/callgraph_sim_tensor71.py sweep --backend gpu --pop v2 --half holdout \
    --feats size,gram,consts,caller,scal,scal_c,shape --configs anchor \
    --out hits.tsv --report r.json
# 逐条一致：CPU 与 GPU 各跑一次，比 hits.tsv 的逐样本命中向量（本次 2,886 条 0 差异）
$PY tools/callgraph_sim_tensor71.py sweep --backend cpu --pop v2 --half holdout \
    --feats size,gram,consts,caller,scal,scal_c,shape --configs anchor --out hits_cpu.tsv
# 边际贡献表（两半各一次；`loo-ref` 5 个特征 / `loo-all` 24 个特征）
$PY tools/callgraph_sim_tensor71.py sweep --backend gpu --pop v2 --half tune \
    --feats all --config-feats all --configs loo-all
# 二阶编码
$PY tools/callgraph_sim_tensor71.py sweep --backend gpu --pop v2 --half tune \
    --feats all --config-feats all --configs second
# 旧/新做法 A/B（**串行**跑，别两个一起跑）
$PY tools/callgraph_sim_tensor71.py sweep --backend gpu --pop v2 --half holdout \
    --feats size,gram,consts,caller,scal,scal_c,shape --configs anchor --mode old
```

### 47.8 与既有章节的关系

* **§44.6 的那句"这个设计我没做"到这里做完了**，并且**它的价值不是加速比**：
  63 号猜"按 tensor 规模推断是秒级"——实测 GPU 内部 **0.51 s**（6 组 × 7 特征 × 3.4M 格），
  **猜测成立**；但把权重空间开大之后**准确率一格不动**（§47.5）⇒ **瓶颈不在算力**。
* **§44.1 的"判别力 ≠ 边际准确率"第三次复现**（第一次 §44.3、第二次 §45.5、这次 §47.3 的 24 特征等权表）。
* **§45.9 第 3 条（换编码）本轮做了**：`cgram_a` 是**判别力**意义上的赢家（单独 54.89%、
  等权留一 −7 个样本），**边际准确率意义上的 0**（叠 REF +1 个样本）⇒ 那条建议**已被试过、可以结案**。
* **§46 的人群与分半一个字节没改**：本节的 975 / 481 / 494、`split_half_addrs`、
  窗口 (0.70,1.40)、`named_linux_348()` 的 344 全部照抄；六组锚点在 v2 留出半上**逐位复现** 85.65 / 87.53 / 88.15。
* **§42 / §44.5 的 GPU 检索结论不变**（那是"全量 top-K"，本节是"同一批相似度的 N 组加权和"，两件不同的事）。

## 48. 换**证据类型**：三条候选（crash 栈 / campaign 关卡表 / 真机帧）的可行性、判据与正对照 —— **三条都抬不动 76.4 / 87.53**；campaign 只能给 **7 个**用途标签，但它**定位到一个结构指纹系统性失败的子群**（留出半 51.9% vs 其余 89.6%，Fisher p=2.6e-6）（2026-11，任务 75）

> **工具**：[`tools/evidence_swap75.py`](../tools/evidence_swap75.py)（`feas1` / `campaign` / `feas3` / `holdout` / `all`）
> **夹具**：[`fixtures/evidence_sources75.tsv`](../fixtures/evidence_sources75.tsv)（三条源逐项可测事实）、
> [`fixtures/campaign_anchors75.tsv`](../fixtures/campaign_anchors75.tsv)（**52 条**锚：地址 / 侧 / 种类 / 关卡号 / 用途 / 已有名字 / 用途对不对得上）、
> [`fixtures/evidence_holdout75.tsv`](../fixtures/evidence_holdout75.tsv)（留出半 before→after + 子群）
> **本节回答的是 71 号（§47.6）与 72 号（§46.5）一起留下的那句话**：现有数据源的信息已被榨干，
> 往上只能"换数据来源的**类型**"。三条候选是任务书 §1 给的。
> **引用口径不变**：headline 仍是 **76.4%（预注册 `scal=0.25`）/ 78.2%（并列桶最高）**（n=165 人群）
> 与 **87.53% / 88.15%**（v2 人群 n=481，§46）；本节**没有**新纪录。

### 48.0 一句话结论 + 五问五答

**一句话**：三条源里**只有 campaign 关卡表能产出锚**，它给出 **52 个地址→用途**、其中 **7 个**落在
没有名字的 12,736 里（0.05%）、**45 个**落在已定名的 975 里（4.62%）—— 两侧覆盖率差 **84 倍**，
所以它**只能当锚/标签，不能当特征**；用它去打分器上跑，留出半 **421/481 = 87.53% → 一格不动**。
本轮真正的收获不是准确率，而是它**圈出了一个难题**：被 campaign 锚住的 27 行留出半样本里
结构指纹只对 **14 行（51.9%）**、其余 454 行 **89.6%**，而且**错的 19 条 19 条都落在同一批关卡闭包里**
（近孪生）—— 那正是 campaign 表能分开、而结构相似度分不开的地方。

| 问题 | 结论 | 档位 |
|---|---|---|
| **(a) ① crash 栈能用吗** | **不能。** Linux 目标构建 `.so` **无 `.symtab`、无任何 `.debug_*`**（28 个节里一个都没有）、`.dynsym` 只有 136 条全是 UND 导入 ⇒ 栈帧只能印 `<unnamed>` + 裸地址；仓库与 `.reference` 里 **0 份**真实崩溃日志/转储；而帧能给的只有「地址 ∪ `panic::Location`」，两者都已全量收齐（13,263 / 527）⇒ **新锚 0** | **观测**（`feas1`，逐项） |
| **(b) ② campaign 关卡表能用吗** | **能，但只够当锚。** 21 段关卡描述字面量的 rel32 xref **21/21** 全落在同一个函数（`0x4ad380` = 关卡数据表）；逐位解码的 arm（21 个分支→14 个函数）+ 两个闭包指针槽（21 个布局闭包 + 10 个开场闭包）+ 6 个文档锚 + 1 个关卡数据表，去重后 **52 个函数**，每个一个用途标签 | **逐位**（xref + 指针槽）+ **观测**（用途） |
| **(c) ③ 真机帧能用吗** | **不能。** 仓库里 **0 帧**（`docs/img` 不存在）；判断更根本：帧要成为地址级锚必须有「可观测量→唯一代码路径」的映射，而帧上能读到的三类东西（字符串 / 几何 / 关卡布局）分别已经能从 `.rodata`、`client/`、campaign 二进制解出，**没有一条指向 12,736**；且无法对 12,736 个函数逐一取帧 ⇒ **两侧覆盖率不可达**（41 号纪律：单侧特征不许用） | **观测**（`feas3`） |
| **(d) 选中哪条 / 有没有泄漏** | 选中 ② 做到底。**有泄漏风险，且必须点名**：两侧覆盖率 **4.62% vs 0.05%（84×）** ⇒ 直接塞进打分器就是把"哪一侧"当信号。本轮**没有**把它做成特征，只做成**锚表** | **观测** |
| **(e) 留出半 before→after** | **421/481 = 87.53% → 421/481 = 87.53%（一格不动）**。原因不是"没测"，是**结构性的**：它能覆盖的 27 行留出半样本，真值**已经由 Location 给出**（同一批地址），它给不出**新的跨构建对**（目标集合那 7 个没有对侧名字）⇒ 加进去无可改写。CI 仍是 §46 的 ±3.02 点量级 | **观测**（`holdout` 自检复现 §46） |

### 48.1 三条源的可行性：逐项**可测**事实（`fixtures/evidence_sources75.tsv`）

```text
$PY tools/evidence_swap75.py all    # 写 fixtures/evidence_sources75.tsv
```

| 源 | 可行性一句话 | 判据（**不看指纹分数**） | 正对照 | 新锚 | 判定 |
|---|---|---|---|---|---|
| ① crash 栈 | 能拿到**地址**，拿不到**名字** | 帧里要有可读符号名（需 `.symtab`/调试信息）或**未被收过**的 `Location` | 无对象可测（0 帧可用） | **0** | **否** |
| ② campaign 关卡表 | 21 关参数逐位可解 → 地址→用途 | 描述字面量 rel32 xref / 逐位解码的闭包指针槽 / `docs/10` §4 §12 的常量锚 | **45/45** 用途对得上（其中 **39 条关号逐位一致**） | **7** | **是（仅作锚）** |
| ③ 真机帧 | 侧向证据（行为），不是地址证据 | 需「可观测量→唯一代码路径」且两侧可测 | 无 | **0** | **否** |

**①的一个容易看漏的地方**：Android 构建有 `.symtab`、Windows DLL 有 COFF 符号表（147,444 条记录 /
939 个 Rust 真名）—— 也就是说"崩溃栈能符号化"这件事**在另外两份构建上成立**，偏偏在**要做匹配的
Linux 那一侧不成立**。而另外两份构建的名字**本来就全在**（§46 的 939/524）⇒ 崩溃栈即使到手，
也只会重复已知信息。**这是"缺的不是数据，是缺对的那一侧"。**

**③的一个容易搞错的地方**：真机帧**不是**没用 —— 它一直是 `client/` 的行为证据（AGENTS.md §1b 的
观测档）。本节的否定只针对**一个具体用法**：拿帧去给 12,736 个 **Rust 函数**做地址级锚。

### 48.2 ②「campaign 关卡表」怎么变成"地址 → 用途"（三条判据，都能逐位复核）

```text
A. 字节级  21 段关卡描述字面量（campaign_data.DESC 的 (vaddr,len)）的 rel32 xref：
          21/21 全落进同一个函数 0x4ad380（= 关卡数据表：key "level_<n>" / title / 描述 / 四模式元组）
B. 逐位     campaign_params.decode_arm() 对 21 个 arm 解出的
          (soldiers, targets, bot 难度, 回合上限, 障碍预设, min_count) +
          两个 fat pointer 的**函数指针槽**：vtable_a[+0x20]（开场闭包）/ vtable_b[+0x20]（布局校验闭包）
C. 文档锚   docs/10 §4 §12 已逐位验证过的一批：0x466d20 开场驱动 / 0x466c40 地形生成 /
          0x476320 士兵数 / 0x46f310 加靶子 / 0x418820 解锁刷新 / 0x442aa0 记录装配
⇒ 去重后 **52 个函数**，每个带一个用途标签（`fixtures/campaign_anchors75.tsv`）
```

**正对照（本轮最硬的一块）**：这 52 个里有 45 个**已经有名字**（975 那一批）。用它们的**已有名字**
检验用途说法，**45/45 全部对得上**，其中 **39 条是关号逐位**（名字里的关卡号必须等于数据表里的关卡号）：

| 检验 | 结果 |
|---|---|
| 模块名与用途一致（`level_manager` / `level_generator` / `game_state_manager` / `campaign_control`） | **45/45** |
| **关号逐位一致**：凡名字里带 `setup_level_<n>` 的（13 个 arm + 20 个布局闭包 + 6 个开场闭包 = **39**），`<n>` 必须等于 campaign 表里该行的关卡号 | **39/39，零反例**（如 `0x4a6980`=`setup_level_14`↔"Level 14"、`0x49e570`=`setup_level_0`↔"Level 0"、`0x4a5e80`=`setup_level_12`↔"Level 12"） |
| 剩下 6 条只能到"模块对得上"这一层（5 个文档锚 + 多关共用的 `0x499740`，名字是 `setup_level` 不带号） | 6/6（**推断**档） |

⇒ campaign 表这条"数据→地址→用途"的链子**是通的**，不是我们编的。**同时这也解释了为什么它抬不动准确率**：
通的那 45 个**早就有名字**，剩下 7 个（`0x4ad380` 关卡数据表、`0x442aa0` 记录装配、
`0x49f360` 布局闭包 L3、`0x49fe80` / `0x4a12f0` / `0x4a2410` / `0x4a2da0` 四个开场闭包）
才是新的 —— 而它们**没有 Windows 对侧的名字/用途对**。

### 48.3 两侧覆盖率（**两个都报**，41 号纪律）

| 人群 | 规模 | 被 campaign 锚住 | 覆盖率 |
|---|---|---|---|
| 正对照（有名字，975） | 975 | **45** | **4.62%** |
| 目标集合（没有名字，12,736） | 12,736 | **7** | **0.05%** |
| 比值 | | | **84×（偏斜向已定名那侧）** |

⇒ 结论只有一句：**它可以当"证据/锚"，绝对不能当"特征"**。硬塞进 `score_same` 就是在拿
"这一行是不是关卡代码"当判别信号 —— 那与 `strs`（`Location` 文件名，正对照 100% vs 目标 0%）同一类错误，
只是没那么极端。

### 48.4 留出半 before → after：**一格不动**，但子群暴露了一个真问题

```text
$CFGFP_CACHE=<v6 缓存> $PY tools/evidence_swap75.py holdout --out fixtures/evidence_holdout75.tsv
REF = W_SAME + scal=0.25（§43.4 预注册），候选池 = 全部 51,985 个 Windows 函数，窗口 (0.70,1.40)
```

| 项 | 数 | 说明 |
|---|---|---|
| 全留出半 top-1（自检） | **421/481 = 87.53%** | 与 §46 的 87.53 **逐位复现** ⇒ 本节的 harness 没跑偏 |
| campaign 锚住的留出半样本 | **27** 行 | 只占留出半 5.6% |
| 其中 REF top-1 正确 | **14/27 = 51.9%**（Wilson95 [34.0, 69.3]） | **比其余行低 37.7 点** |
| 其余 454 行 | **407/454 = 89.6%**（Wilson95 [86.5, 92.1]） | 对照 |
| Fisher 精确检验 | **p = 2.6e-6** | 不是小样本噪声 |
| 错的 19 条里，top-1 落在**同一批锚的对侧** | **19/19** | 全部是关卡闭包的**近孪生**（如 `0x49e880` 被认成 `setup_level_0` 的另一个闭包） |
| **before → after** | **421/481 → 421/481** | campaign 给不出新的跨构建对 ⇒ 无可改写；CI 不变 |

**怎么读这张表（重要，别读成"87.53 之上没涨"就完事）**：
① 它**复现**了 headline，说明"加 campaign 进去也不动"是**测出来的**，不是推的；
② 它**定位到一个系统性弱点**：21 关的开场/校验闭包是同一份代码换常量，**结构指纹在它们之间没有分辨力**
（19/19 的错都在这个族里）。⚠ 这里只**测了**"错全部落在族内"这一个事实；
"结构特征能落到这个族、但落不到具体第几关"是**推断**（缺的证据：族内逐对的分数分布，本轮没测），
它与 71 号"`gram` 是唯一有边际的特征"并不矛盾；
③ 所以 campaign 表真正的价值是**给这个族贴标签**，而不是提高整体 top-1。它现在只能贴 **Linux 一侧**的标签
（那 7 个），**贴不出对侧** —— 这一步需要 Windows 侧同一份 `.data.rel.ro` 记录做同样解码，**本轮没做**（见 §48.6）。

### 48.5 三条都抬不动，各缺什么（把"否"写清楚）

| 源 | 缺的那一样东西 | 补上它值多少 |
|---|---|---|
| ① crash 栈 | **Linux 侧的可符号化产物**：`.symtab`/调试文件，或一份**真的** Linux 崩溃栈 | 0 —— 名字集合（939/524）已经全在，缺的从来不是名字而是**锚**（72 号） |
| ② campaign | **Windows 侧的同一份解码**（把 21 关的闭包记录在 DLL 里解出来）+ **7 个函数**的对侧身份 | 最多 +7 对独立锚（12,736 的 0.05%），对 headline 仍然是 0 |
| ③ 真机帧 | **「帧→唯一代码路径」的可测映射**，且两侧都能取帧 | 现有帧数 0；即便有帧，也只能覆盖"能被看见的"那一小撮函数 |

⇒ **本轮结论：换证据类型这条方向，三条候选都不能把 76.4 / 87.53 往上抬。**
要继续往上，缺的不是又一种特征、也不是又一批样本，而是**Linux 侧的一批独立锚**（§46 的结论在此被第二次证实）。

### 48.6 遗留 / 未做 / 诚实边界（**这一节请和上面的数字一起读**）

1. **没做 Windows 侧的 campaign 解码。** 只做了"Linux 侧→用途标签"。Windows 侧的解码是**可行**的
   （同一份 21 段描述、同一套 `.data.rel.ro` 记录布局、且有 COFF 名字可当正对照），
   但**本轮没做**，所以"能不能给那 7 个函数配到对侧"是**未知**，不是"不能"。
2. **`45/45 用途对得上` 的判据是"模块名 ∈ 预期集合 + 开场闭包关号一致"**，它是**弱一些的自动判据**。
   其中 **39 条关号一致是硬的（逐位、零反例）**，其余 6 条只到"模块对得上"这一层 ⇒ 后者是**推断**。
3. **`0x4ad380 = 关卡数据表` 的用途标签**来自 `docs/10` §2 的既有结论 + 本轮 21/21 xref；
   本轮**新加**的只是"xref 21/21 全落在它里面"这一个字节级事实。
4. **留出半子群的 51.9% 是小样本**（27 行，1 个样本 = 3.7 点）。它**不能**用来给 12,736 做点估计；
   能说的只有"显著低于其余行（p=2.6e-6）"这一条。
5. **本轮没有动任何特征、权重、分半、窗口、候选池**；`callgraph_fingerprint.tsv` 一个字节没改
   （`git diff --stat` 可查），所以 76.4 / 78.2 / 87.53 / 88.15 这套口径不受影响。
6. **`holdout` 子命令用的 `load_fp("win")` 是 v6 缓存**（`CFGFP_CACHE`）—— 第一次跑要 2 分钟反序列化，
   数字与 `docs/02` §47 的 CPU 路径同源（那里逐格对过 2,886 条）。

### 48.7 复跑命令

```bash
export PY=<venv>/bin/python CFGFP_CACHE=<v6 缓存目录> GW2_SO=<.reference>/game/libgraphwarrust.so
$PY tools/evidence_swap75.py feas1                 # ① 崩溃栈：符号化清单 / 产物 / 上界
$PY tools/evidence_swap75.py campaign --out fixtures/campaign_anchors75.tsv   # ② 锚表 + 正对照
$PY tools/evidence_swap75.py feas3                 # ③ 真机帧
$PY tools/evidence_swap75.py holdout --out fixtures/evidence_holdout75.tsv    # ④ before→after（2 min）
$PY tools/evidence_swap75.py all                   # 三条 + 汇总 TSV
```

### 48.8 与既有章节的关系

* **§47（71 号）**："加特征/调权重"已关 —— 本节**没有**新增任何特征，新源的产出是一张**锚表**，不是一列相似度。
* **§46（72 号）**："扩正对照"已关（瓶颈是锚）—— 本节**第二次独立证实**：唯一能产出新锚的源只给 7 个。
* **§45（70 号）**：补间接调用图边际 0 —— 本节同型现象："**判别力/覆盖率 ≠ 边际准确率**"，
  只是这次的例子是"覆盖面 ≠ 可用面"。
* **§43（57 号）**：新证据来源（`scal`）**那次是涨的**（72.7 → 76.4）；本节三条**都不涨**。
  差别在于：`scal` 是**同一个函数上的新取值**（两侧都算得出来），本节的源是**函数的身份标签**
  （对侧算不出来）—— 这就是"换类型"最容易被漏掉的那道坎。

## 49. 全**序列**对齐（arm64 `.symtab` 顺序 + 体量 ⇒ x86 13,263）：预注册 headline **4/344 = 1.16%**，比结构指纹低 75 个点；**根因不是算法是结构** —— 两条序列的真值秩对 **LIS 只有 50.6%**（同 ISA 44.0%、同 OS 换版本 24.7%），即**函数块被整体置换**；近孪生族在**收敛带宽**下反而 **21/27 = 77.8%**（结构指纹 14/27 = 51.9%）（2026-11，任务 93）

> **工具**：[`tools/seq_align.py`](../tools/seq_align.py)（`truth` / `run` / `verify` / `sweep` / `brute` / `selftest` / `print-config`）
> **预注册**：[`fixtures/seq_align_prereg93.md`](../fixtures/seq_align_prereg93.md) + [`.sha256`](../fixtures/seq_align_prereg93.sha256)
> （`PREREG` 规范 JSON `sha256 = 5091edb4…`，`prereg_version = 93-v2`；**commit `8ac06a2` 在跑留出之前**）
> **夹具**：[`fixtures/seq_align.tsv`](../fixtures/seq_align.tsv)（13,263 行 = **预注册 P0** 的输出）、
> [`fixtures/seq_align_conv93.tsv`](../fixtures/seq_align_conv93.tsv)（13,263 行 = **post-hoc 收敛带宽 `band=1024`** 的输出，下游想用就用这一份，但要按 §49.6② 打折）、
> [`fixtures/seq_align_truth93.tsv`](../fixtures/seq_align_truth93.tsv)（**留出真值 344 对**，`control_pairs('android','linux')` 严格 Location join，只用于验证）
> **本节回答任务书 `dispatch/93` 的问题**：把"顺序"当作**独立轴**能不能救回 12,736 个无锚函数。
> **一句话答案**：**不能 —— 但失败点不在对齐器，在两条序列本身**；而它在一个 27 行的子群上**赢了结构指纹 26 个点**。

### 49.0 一句话结论 + 六问六答

**一句话**：预注册的（无锚、`band=256`）headline 是 **4/344 = 1.16%**，远低于结构指纹的 76.4%，
按任务书 §2② 就该如实报「这条轴不如结构指纹」。但把这条轴拆开量之后，**失败的原因不是"顺序没用"**，
而是 **arm64 与 x86 两份构建的函数**块**顺序不一致**：344 对真值的秩对里，
**最长保序子序列只有 174 条（50.6%）** —— 这**不需要任何对齐器**就能算出来，是"任何保序对齐"的硬上限；
而**块内**顺序却高度一致（窗口 ±5 内 LIS 92.1%、相邻对 `di == dj` 72.0%）。
⇒ 真正可用的做法是**先解块置换、再在块内对**，而不是全局单调 DP；本轮的"锚点分段"变体（锚 = tune 半、
评估 = holdout 半，互斥）证明这个方向是通的：**holdout 半 82/173 = 47.40%**（预注册协议内的第二组数）。
在**近孪生族**（§48 那 27 行）上，把带宽放宽到收敛（`band=1024 ≡ 2048`）后**顺序轴给对 21/27 = 77.8%**，
**高于**结构指纹的 14/27 = 51.9% —— 这是本轮唯一的"质变"证据，且**是 post-hoc**（见 §49.4 的口径）。

| 问题 | 结论 | 档位 |
|---|---|---|
| **(a) 两条序列多大** | x86 **13,263**（Ghidra 起点表 ∩ `.text`，体量 = 下一起点 − 本起点）；arm64 **18,793 条 `.symtab` FUNC → 12,609 个不同 `.text` 起点**（体量 = `st_size`，与 §35.1 的 Android 宇宙 12,609 逐数相同）。体量中位 176 / 196 B | **观测** |
| **(b) 预注册 headline** | **4/344 = 1.16%**（`band=256, gap=0.15`，**无锚点** ⇒ 与真值零重叠）。分档 A 0/24、B 0/35、C 4/69、none 0/216 | **观测** |
| **(c) 预注册网格（选择只看 tune 半）** | `band=512, gap=0.05` 在 tune 半最好 ⇒ **holdout 半 19/173 = 10.98%**（全体 37/344 = 10.76%） | **观测** |
| **(d) 锚点分段变体**（锚 = tune 171，评估 = holdout 173，**互斥**） | **holdout 半 82/173 = 47.40%**；档 A **165/179 = 92.2%**。⚠ 这是**半监督**：用了 171 条真名当分段边界 | **观测** |
| **(e) 覆盖率**（12,736） | P0：A **2,887 (22.7%)** / B 1,418 (11.1%) / C 2,424 (19.0%) / 无对齐 **6,007 (47.2%)**；收敛带宽下 A **3,781 (29.7%)** | **观测** |
| **(f) 近孪生 27 行** | 预注册 P0 **0/27**、网格选中 **1/27**；**收敛带宽（post-hoc）21/27 = 77.8%**（结构指纹 **14/27 = 51.9%**） | **观测**（口径见 §49.4） |

### 49.1 两条序列（口径写死，两个坑先记下）

| 侧 | 来源 | 条数 | 体量 |
|---|---|---|---|
| A x86-64 | `.reference/steam/2026-08-28/` 的 **`analysis/funcstarts_ghidra_va.pkl`** ∩ `.text` | **13,263** | 下一起点 − 本起点（末条补到 `.text` 尾） |
| B arm64 | `.reference/steam/android-2.0.60/` 的 `.symtab` **STT_FUNC** ∩ `.text` | **18,793 条 → 12,609 个不同起点** | `st_size` |

**坑 1（会算错一半地址）：任务书里那份 pkl 的文件名叫 `funcstarts_ghidra_va.pkl`，但它的值域实测就是 ELF VA**
（0x37b940…0x94eb84，与 x86 `.text` 首尾逐字节重合，13,263 条全在内；**不要**再减 `0x100000`）。
减了之后只剩 11,593 条落在 `.text` 里 —— 与 `tools/three_way_match.py:elf_universe` 的读法（不减）一致。
**坑 2（18,793 ≠ 可对齐条数）**：18,793 是**符号条目**，同一地址有 `.llvm.<n>` 克隆等多条（454 个地址重复），
另有 244 条不在 `.text`。序列要的是**不同起点** = **12,609**，它恰好等于 §35.1 表里 Android 的"函数数"，
两条独立路径互校。

体量分布（两侧同量级，这是"顺序+体量"能用的**必要**条件，但不是充分条件）：

| 分位 | p05 | p25 | 中位 | p75 | p95 | 最大 |
|---|---|---|---|---|---|---|
| x86 | 16 | 64 | 192 | 464 | 1,616 | 24,880 |
| arm64 | 12 | 76 | 196 | 440 | 1,360 | 35,364 |

### 49.2 算法与预注册：**max-sum** 保序 DP + 「强制换搭档」的分数损失做置信

```text
q(i,j) = (1.0·S + 0.5·C)/1.5        S = exp(−(ln 体量比 /0.30)²)，超出 [0.40,2.20] ⇒ S = 0（硬闸）
                                    C = 1 − mean_{±1..±6}|Δln 邻域体量| / ln3（少于 4 对邻域则不计）
目标 = max Σ q(匹配) − 0.15·(跳过数)   保序；跳过允许两侧都发生（内联 / ICF / 单侧单态化）
DP   = 带状 |j − 中心曲线(i)| ≤ band；前向 F、后向 B 都是 max-sum（每行 O(band)）
决策 = **回溯 Viterbi 路径**（1:1 + 保序），路径外的行记"跳过"
置信 = margin = 强制把这一行换到次优搭档的**分数损失**（与 q 同量纲）；档 A/B/C = margin ≥ 0.50/0.25/0.05
       且 q ≥ 0.10（`q_min`），否则"无对齐"
```

**为什么不是 sum-product（写在预注册里的取舍）**：线性跳步罚分下"跳 A / 跳 B 的交错顺序"是**不同路径**，
路径数按二项式增长；13,263×12,609 上"全跳过"那一族的权重是
`exp(−0.15·25,872)·C(25,872,13,263) ≈ e^{1.4e4}` 倍于任何含匹配的对齐 ⇒ **匹配后验被路径计数淹没**
（实测 band=64 时 12,736 行里 10,219 行落到最低档、行内归一最大后验只有 0.2–0.4）。
换成 max-sum 后置信改用"强制换搭档的分数损失"，与路径计数无关。（sum-product 版同样做过穷举对拍，
`max|ΔZ| = 3.55e-15`；换掉它是**建模**理由，不是数值问题。）

**实现正确性（先证再跑）**：`brute` 子命令在 150 组随机小序列（2×2…4×5）上把 DP 与**穷举所有保序对齐**逐项对拍 ——
最优分 `max|ΔZ| = 4.44e-16`（0/150 不符）、**强制匹配分** `max|Δ| = 4.44e-16`（0 格不符）、
回溯路径（保序 + 1:1 + 分数 == 穷举最优）0/150 不符。合成自检（**不碰真值**）：保序 +15% 删 +300 插入
+3% 增 +18% 体量噪声 ⇒ 恢复 **98.7%**，A/B/C/无 四档精度 **99.41 / 95.18 / 78.04 / 11.25%**，
**乱序阴性对照 0.04%**。

### 49.3 三条验收（全部照任务书 §1.3 报）

```text
$PY  tools/seq_align.py --work <work> truth          # 两条序列 + 真值 344 对 + 目标集合 + 近孪生 27
python3 tools/seq_align.py --work <work> brute --n 150
python3 tools/seq_align.py --work <work> run --out fixtures/seq_align.tsv      # 预注册 P0
python3 tools/seq_align.py --work <work> verify --misses
python3 tools/seq_align.py --work <work> sweep --jobs 6                        # 16 组，选择只看 tune 半
python3 tools/seq_align.py --work <work> run --anchors tune --band 512 --out <tmp>.tsv
```

**① 留出准确率**（344 对；真值 = 严格 Location join，**与 P0 的任何输入零重叠** —— P0 只用体量与顺序）

| 配置 | 口径 | top-1（地址） | top-1（名字） | 档 A 精度 |
|---|---|---|---|---|
| **P0（预注册）** `band=256 gap=0.15` 无锚 | 全体 344 | **4 = 1.16%** | 4 = 1.16% | 0/24 |
| 预注册网格选中 `band=512 gap=0.05`（选择只看 tune 半） | holdout 173 | **19 = 10.98%** | — | 31/53 = 58.5% |
| 锚点分段（锚 = tune 171） | holdout 173 | **82 = 47.40%** | — | **165/179 = 92.2%** |
| 收敛带宽 `band=1024`（≡ `2048`，**post-hoc**） | 全体 344 | 67 = 19.48% | 82 = 23.84% | **56/73 = 76.7%** |

**② 覆盖率（12,736）**

| 配置 | A | B | C | 无对齐 |
|---|---|---|---|---|
| P0（预注册） | **2,887 (22.7%)** | 1,418 (11.1%) | 2,424 (19.0%) | 6,007 (47.2%) |
| 收敛带宽（post-hoc） | **3,781 (29.7%)** | 1,469 (11.5%) | 1,985 (15.6%) | 5,501 (43.2%) |

Viterbi 路径本身在 P0 上匹配 9,648 / 跳过 3,615（13,263 里）。

**③ 近孪生族 27 行**（§48.4 那 27 行，结构指纹 **14/27 = 51.9%**）

| 配置 | 给对 | 说明 |
|---|---|---|
| P0（预注册，`band=256`） | **0/27** | 27 行全在"无对齐/低档" |
| 预注册网格选中（`band=512`） | 1/27 | |
| **收敛带宽 `band=1024 ≡ 2048`**（post-hoc） | **21/27 = 77.8%** | **比结构指纹高 26 个点**；档 A 占多数 |

### 49.4 为什么会输：**顺序轴的结构上限 = 50.6%**（这一小节不需要对齐器）

把 344 对真值按 x86 秩排序、取 arm64 秩的**最长上升子序列**（LIS）—— 任何**保序**对齐最多只能拿到这么多：

| 量 | 值 |
|---|---|
| 344 对真值的秩对 LIS | **174/344 = 50.6%** |
| 窗口 ±5 / ±10 / ±20 / ±50 内的 LIS 比例 | **92.1% / 88.8% / 83.2% / 74.3%** |
| 相邻真值对的 `di == dj`（秩同步平移） | **247/343 = 72.0%** |
| 相邻真值对的 arm64 秩**逆序** | 28/343 = 8.2% |
| 秩对偏移 `j − i·NB/NA` 的范围 | **−1,373 … +2,311** |

⇒ **两条构建的函数是"块内保序、块间置换"**：块内秩同步平移（±5 内 92%），
块与块之间整体换位（偏移能从 −1,373 跳到 +2,311）。这正是 rustc **CGU 划分/排布随 target 与版本变化**
的形态 —— 而 x86 侧是 2026-08-28、arm64 侧是 2.0.60，**既跨 ISA 又跨版本**。

同一把尺子量其它构建对（都用 `control_pairs` 的严格 join，**同样只看顺序**）：

| 配对 | LIS | 说明 |
|---|---|---|
| android ↔ linux（跨 ISA + 跨版本） | **174/344 = 50.6%** | 本轮的对象 |
| win ↔ linux（**同 ISA** + 跨版本） | **149/339 = 44.0%** | ⇒ 换 ISA **不是**主因 |
| win_old ↔ win（同 ISA + 跨版本） | **57/231 = 24.7%** | ⇒ **换版本就足够把块序打散** |

**这一条是本轮最该记住的负结论**：`tools/sym_match.py` 观察到的"79% 相邻对索引差相同"和
"全局保序对齐只有 1%"**不矛盾** —— 前者是**块内 / 族内**性质，后者是**块间 / 全局**性质。
把局部性质当全局性质，就是本轮预注册 P0 失败的根因（也是我一开始估错 band 的原因：
真值偏移跨 ±2,300，而预注册只给了 ±256）。

⇒ **顺序证据按域读的现值写在本文件 §35.12b**：
**近孪生族 37/44 = 84%（tier A 28/28 = 100%）/ 其它 31/282 = 11% / 全库 20.9%**。
那个 79%（以及本节的 72.0%「`di == dj`」）都只能当"块内仍在保序"的证据，**不能**当"顺序轴全局准确率"引用；
族外那 11% 才是"给 12,736 定名"时的上限。

### 49.5 规模与墙钟（单机、DP 串行、网格 6 进程）

| 项 | 格数 | band | 进程 | 墙钟 |
|---|---|---|---|---|
| P0 一遍（前向 + 后向 + 回溯） | 6,803,919 | 256 | 1 | **2.6 s** |
| 收敛带宽 `band=1024` | 27,175,887 | 1024 | 1 | **7.2 s** |
| `band=2048`（与 1024 **逐格同解**） | 54,338,511 | 2048 | 1 | 11.9 s |
| 预注册网格 16 组（`sweep`） | 6.8M–13.6M/组 | 64–512 | **6** | **12.8 s** |
| 穷举对拍 150 组 | ≤ 1e3/组 | — | 1 | 1.3 s |

DP 递推是**前驱依赖**的（每行依赖上一行与同行左侧），所以不并行；并行只发生在网格（配置级）。
内存峰值：band=256 **518 MB** / band=1024 ≈ 1.1 GB（每进程），实测 `ru_maxrss`。

### 49.6 遗留 / 未做（照实写，别读成"都做完了"）

1. **锚点分段只做到"半监督"这一层**：锚点用了 171 条真名（tune 半），所以 47.40% **不是**无监督准确率，
   它回答的是"**如果**能解出块置换，块内能拿到多少"。**真正的下一步是自动解块置换**（见 §49.7），
   本轮**没做**。
2. **`band` 是在看过留出之后放大的**（256 → 512 → 1024）：只有 256 是预注册，512 是**预注册网格内的选择**，
   1024/2048 是 **post-hoc**。支撑 1024 的**非真值**理由是**收敛**（1024 与 2048 逐格同解，67/344 相同），
   但"我先看了 1.16% 才去放大"这件事必须写在明面上 —— **§49.3 表里 post-hoc 的行不许当 headline 引用**。
3. **近孪生 21/27 是同一批 post-hoc 配置上的数**。它在**同一个留出人群**里，只是切了个子群，
   所以它是"**新假设**"，不是"预注册验证过的结论"。要转正，得把 block-permutation 那一步做成
   **预注册的新一轮**（真值集与评估集互斥）。
4. **`q_min=0.10` 与三档 margin 阈值只在合成数据上标定过**：真值上档 A 的精度 76.7%（n=73）与
   结构指纹的 76.4% 打平，但**覆盖率只有 29.7%**，两者不能直接比。
5. **跨版本对照只做了 3 对构建**（android/linux/win/win_old），early2026 与 windows-2.0.60 的
   **`.pdata` 顺序**没单独量；LIS 口径依赖 `control_pairs` 的严格 join，join 错一条就少一条。
6. **没有碰** `src/` `client/` `dispatch/` `fixtures/guardrails.json`；本节**没有一个数字**来自 `cargo test`。

### 49.7 建议的下一步（按性价比排序）

1. **先解块置换，再块内对齐**（这是本轮唯一指向"质变"的做法）：
   CGU/块级指纹可以**不依赖顺序**地先配块（块内体量直方图 + 常量集合 + 被调者计数），
   再把本工具当成**块内**的窄带 DP（`band=64` 就够）。锚点变体已经把这条路的天花板量出来了：**47.4%**。
2. **拿本轮的对齐表当"结构指纹的独立第二意见"**：档 A 的精度 76.7%（n=73）与指纹同量级但**证据独立**，
   两路取交/取并都可能改写那 27 行；这是**不需要新数据**的合并实验。
3. **别再在"全局单调"上加带宽**：`band=1024 ≡ 2048` 已经收敛（19.48%），再加带宽一分不涨。

### 49.8 与既有章节的关系

* **§35 / §43 / §44 / §46 / §47 / §48** 是**同 ISA**（Linux↔Windows）的结构指纹线，引用口径是 **76.4%（预注册）/ 78.2%（并列桶最高）**，v2 人群是 **87.53%**。本节是**跨 ISA** 的**顺序**线，**不参与**那个口径，也不改写它。
* **§48.4 的 27 行**：本节给了它一个新的对照数（**21/27 对 14/27**），但**口径不同**（见 §49.6 第 3 条），引用时必须连口径一起引。
* **§42（GPU 检索）/ §47（张量 + 批加权）**：本节**没有**用 GPU —— DP 前驱依赖，且规模（6.8M–54M 格）单核 2.6–12 s 就完事，与 §47 的"瓶颈不在算力"同型。
* **§46.3③**："真配对 size 比 96% 落在 (0.70,1.40)" —— 本节 `size_sigma=0.30` 与硬闸 `[0.40,2.20]` 与它同向。

### 49.9 回归数字（本节只改了 `tools/` `fixtures/`（文本）`docs/`，`src/` 与 `client/` 一个字节没动）

| 项 | 命令（都在分支工作区、私有 `CARGO_HOME`/`CARGO_TARGET_DIR`） | 结果 |
|---|---|---|
| `cargo test --offline` | — | **1756 passed / 0 failed / 1 ignored**（72 个 test 二进制） |
| `fire` 轴 | `cargo run --release -q --example replay_attrib -- --dir <403 份快照> --drive fire --policy default` | 内容命中 **647** / 1080 |
| `batch` 轴 | 同上 `--drive batch` | 内容命中 **647** / 1080 |
| `batch_conv` 轴 | `cargo run --release -q --example batch_conv -- --dir <快照> --policy strict` | 内容命中 **637** / 1080（种类序列 1075/1080；变好 128 批 / 变差 0 批） |
| headless 14 脚本 | `for f in assemble_check … spike_class_check; do $GODOT --headless --path client --script res://tools/$f.gd; done` | **1926 passed / 0 failed**；`play_flow` 另有 **4 条 SKIP**（`SKIP 真实回放（1793897298 不在本机）—— 第 15 组 4 条不计入`）⇒ 与文档的 **1930** 对得上（1926 + 4） |
| `selftest` | `GODOT=… bash client/run.sh selftest` | **654 passed / 0 failed / 3 skipped** ⚠ 文档基线是 **717 / 0 / 1**，本工作区**少 63 条**：3 个 skip 里 2 个是"约定的样本回放不在本机"（`1793897298` / `1783255495`），另有 `[gw2/net] join failed`（真服务端那组跑不起来）。**这不是本节改出来的**（`src/` `client/` 零 diff），但它**没有复现 717**，留给 master 侧核对 |

三轴都是在 `.reference/replays/gw2-replays-snapshot/replays`（**403 份冻结快照**）上量的，没有往快照里放任何新样本。
