# 12 · 随机源与两类非确定性

本文说明游戏内部随机数的来源、可观测性，以及为什么某些行为在原理上不可跨进程复现。关卡障碍的具体生成公式见 [11-levelgen.md](11-levelgen.md)。

## 1. 两类非确定性总览

原版游戏存在两条相互独立的随机熵流，分工清晰（观测）：

| 类别 | 熵源与机制 | 影响的玩法/协议输出 | 可复现性 |
|---|---|---|---|
| **A 类（顺序熵，可钉死）** | Rust 标准库 `HashMap` 的 `RandomState`（SipHash-1-3），每线程经 `getrandom(16)` 播种，每新建一个 map 将 `k0` 加一 | 回合出场顺序、开局全量同步批（13 类消息，占全局部报约 45%）与外观回复的遍历顺序 | 固定每线程 16 字节哈希种子及 map 创建序列后可跨进程完全复现 |
| **B 类（内容熵，ChaCha 流）** | `rand_chacha`（线程局部 `thread_rng()`），首次调用时经游戏自身 `getrandom` 包装惰性播种 | 关卡障碍数量/坐标/半径、玩家配色起点、Bot 名字、士兵初始坐标、AI 进化函数 | 固定运行时 ChaCha 密钥与计数器后可逐位重放；缺乏种子时离线不可复现 |

此外，墙钟类字段（`current_tick`、`end_of_turn_tick`、`active_tick`、`start_tick`）与 AI 25 s 墙钟截断本质受宿主机时钟影响，即使同时固定两类熵源也仍存在 1–26 tick 差异。

## 2. ChaCha 随机源定位与惰性播种

- **算法确证（观测）**：反编译块函数 `0x750f30`（Ghidra `FUN_00850f30`）可见 `.rodata` 的 `"expand 32-byte k"` σ 常量（Ghidra `0x29cb40`）与标准 ChaCha quarter-round（`<<12/>>20`、`<<7/>>25`）。状态布局为 12 个 `u32`：`[0..8]` 为 32 字节密钥，`[8..10]` 为 64 位计数器，`[10..12]` 为 nonce，单次生成 4 块（256 字节）。
- **运行时状态读取（观测）**：挂钩 `next_u64`（`0x47f700`）可从首参直接读出 ChaCha 状态指针（工具：`tools/dump_rand_state.js`、`tools/capture_rng_and_obstacles.js`）。
- **惰性播种与多线程实例（观测）**：首次进入 `0x47f700` 时 8 字密钥全 0，返回后已填充随机密钥；播种前游戏自身包装 `GW+0x907c66` 执行 3 次 16 字节 `getrandom`（Rust `getrandom` crate 直接走 Linux `syscall(318)`，仅挂钩 libc `getrandom` 会漏采）。实测中 `next_u64` 出现多个不同状态指针，证实 `thread_rng()` 在服务端与 AI 等不同线程间各自独立。
- **种子派生细节（未知）**：抓到的 16 字节原始熵与最终 ChaCha 密钥字节不直接相等，中间存在派生步骤；端到端重放直接使用运行时密钥，不受该细节影响。

## 3. HashMap 迭代序与出场顺序实证

实测（`tools/capture_hashmap_order.js`）证实，约 45% 的协议消息顺序和回合出场顺序均由 `HashMap` 迭代序决定，而不受 ChaCha 流控制：

1. **受影响的 13 类全量重发批**：`TeamInfo`、`ColorInfo`、`SkinGraphicsInfo`、`FaceGraphicsInfo`、`HatGraphicsInfo`、`NameInfo`、`RankInfo`、`PlayerInfo`、`SoldierInfo`、`PosInfo`、`LifeInfo`、`FunctionInfo`、`EntityEffectInfo`，以及加入时的外观回复。同一批内两次 `PosInfo` 遍历顺序不同，印证每个 `HashMap` 实例各有独立的 `RandomState` 键。
2. **不受影响的顺序**：实体首次创建批（`PlayerInfo` → `SoldierInfo`）严格按加入顺序发出；跨 12 次运行完全一致。
3. **双熵钉死实验（观测）**：
   - 仅钉住 `getrandom(16)` 哈希种子（种子 A 与种子 B 各多轮运行）：`SoldierInfo` 顺序在同一组种子内 100% 相同（A 组恒为 `230,234,231,233`，B 组恒为 `230,233,231,234`），换种子即换顺序；此时内容字段（障碍、颜色、坐标、AI 函数）仍随 ChaCha 变化。
   - 同时钉住哈希种子与 32 字节 ChaCha 种子（`syscall(318)`）：两次独立进程全量报文按到达序比对达 **345 / 370 帧逐字节相同**（另一组种子为 **351 / 372 帧**），43 / 48 类消息的内容与顺序全同，剩余 5 类差异全部集中在墙钟 tick 字段（`EndOfTurnInfo`、`TickReply`、`FunctionActive`、`LifeQueuedDeath`、`EffectInfo.start_tick`）。

> **可复核性说明**：早期 10 局 `TurnInfo` 出场序与 6 局随机流原始 JSON 保存在临时工作区 `.agent-work/` 且已清理，上述分流否证记录属历史观测；如需重新采集入库，可使用仓库内的 `tools/hook_seed_order.js` 与 `tools/capture_turnorder_rng.js` 并将结果落入 `fixtures/`（勿混入冻结回放快照）。

## 4. 对复原实现与对拍口径的影响

- **顺序不可推导**：`src/graphwar_turn_manager.rs` 仅维护每名玩家的 `Vec<soldier_id>` 与游标，不尝试模拟原版 `HashMap` 出场顺序；单机/自建服务端采用明确声明的自定顺序（同队按 ID 升序 + 两队交替）。
- **对拍退化口径**：由于复现 `HashMap` 顺序不仅需要每线程 16 字节熵，还依赖每个 map 的动态创建序号与跨局漂移的实体 ID，离线回放对拍按回放文件既定顺序消费，或按消息内容多重集比对，不要求无种子推导批内顺序。

## 5. 仍未确定的细节

1. 仅钉哈希种子时偶发一次首发玩家翻转（6 次中 1 次，双钉 3/3 未出现），疑似由 `HashMap` 创建序号漂移引起，需更大样本量验证（推断）。
2. 同配置连打多局时实体起始 ID 偶尔漂移（如 446/450/451），具体触发时机未查（未知）。
3. 各业务 `HashMap` 实例与 `RandomState` 序号的完整映射表尚未建立（未知）。
