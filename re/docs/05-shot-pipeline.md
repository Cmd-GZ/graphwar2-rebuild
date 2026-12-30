# 05 · 开火与结算全链路

主控模块：`src/graphwar_shot_calculator.rs`（开火结算主函数 `0x3c2bc0`，约 12 KB）与 `re/scaffold/shot_settle.rs`。本文按时间顺序串联从玩家提交表达式到产生协议事件的完整流程。

## 1. 单次开火流程

```text
① 输入文本 "sin(x)"
   │  graphwar_function_input.rs    物理键盘单独处理死键 ^ 和 43 种 ^ 前缀插入，更新回调先收到原文（观测）
   ▼
② 前缀 token 列表
   │  math_function.rs @0x4ed670    归一化、分词并转成前缀序列，玩家解析路径不做 AI 常量折叠（观测）
   ▼
③ 修正常数与函数串重写（仅 Normal 模式）
   │  graphwar_shot_calculator.rs   取射手坐标 @0x3c2f20；计算 c = y0 - f(±x0) @0x3c5f70
   │                                拼装修正文本 "f(x) + c"（3 位小数）并重解析（逐位）
   ▼
④ 等弦长点序列采样
   │  graphwar_shot_calculator.rs   经 GOT 槽 0x9bac98 间接调用 0x3c2530，step = 0.01（逐位）
   ▼
⑤ 障碍掩膜截断与挖洞
   │  graphwar_shot_calculator.rs   先乘 1000，再除 50，最后按轴加 500 或 300，查 1000×600 掩膜。
   │                                命中障碍即停并在停点以 fill=0xFF, r=0.5 挖洞（逐位）
   ▼
⑥ 实体命中扫描（在保留路径前缀上）
   │  graphwar_shot_calculator.rs   遍历存活士兵与靶子，按 ID 排除射手（0x3c4452/0x3c3e81）；
   │                                严格 distance < radius（位置表第三个 f64）判定命中，弹道继续（观测/逐位）
   ▼
⑦ 生命排队与协议事件广播
   │  graphwar_life_manager.rs      产出 FunctionInfo / FunctionPoints / LifeQueuedDeath /
   │  graphwar_game_state_manager   EffectInfo / QueueDestroyObstacle / FunctionActive（观测）
   ▼
⑧ 回合末胜负与靶子复原检查
      graphwar_game_state_manager   0x4759f0 校验回合上限与两队存活，必要时复原靶子或进入 EndingGame（逐位）
```

## 2. 修正常数 `c`（仅 Normal 模式）

〔观测〕采样器直接写入起点 `(x0, y0)`。普通模式还按该位置计算竖直平移量。

```text
x0' = flip ? -x0 : x0
c   = y0 - f(x0')
```

- 〔逐位〕`0x3c5c50` 保留原文并补齐未配对的左括号。`0x3c5f70` 按原文求值，将结果以三位小数追加，保留负零的 ` + -0.000`。写入函数管理器后重新解析，曲线值可能与起点纵坐标略有差异。见[验证 §39](06-verification.md#39-轨迹采样与函数修正)。
- **ODE 模式不做修正**：`Mode::Ode` 直接从 `(x0, y0)` 进行 RK4 积分，不添加修正常数；界面偏移标签置空，API 层返回 `offset = NaN`。

## 3. 微分方程模式（`Mode::Ode`）

- 核心接口：`shot_points(..., Mode::Ode, false)`；GDExtension 门面方法为 `GW2Rebuild.path_calculate_mode(expr, x0, y0, direction, mode)`，其中 `mode` 为字符串 `"normal"` / `"ode"`（大小写不敏感，非法值返回 `error: "bad_arguments"`）。
- `fixtures/path.tsv` 中包含 112 条 ODE 夹具（`flip = 0/1` 各 56 条），与原版机器码逐点逐位一致。

## 4. 关键协议数据结构

```rust
FunctionPointsEvent {
    start_x: f64,
    start_y: f64,
    end_x:   f64,   // 曲线终止处的 x 坐标
    // 注：线上协议与回放中不传输完整点数组，客户端/回放播放器按函数与起点本地重算
}
```

## 5. 同时回合制的批内结算顺序

在同时回合制（`SimultaneousTurns`）中，同一批次的多发齐射并非共用“批开始时刻”的静态掩膜：同一批内先爆炸的弹道在掩膜上挖出的洞，对同批后到达该区域的弹道可见。因此**报文公告顺序 ≠ 实际结算顺序**。

- **当前默认实现（`SampleInterleaved`，`re/scaffold/offline_match.rs::Match::fire_batch` / `re/scaffold/shot_settle.rs::resolve_points_interleaved`）〔逐位〕**：
  1. 三平台原版 `calculate_shot_results`（Linux `0x3c2bc0` / Windows `0x11d640` / Android `0x3b5770`）完全一致：在批初克隆的临时掩膜上，外层按采样点索引 `I = 0..max_len` 交错推进、内层按 `get_current_turn_soldiers` 顺序遍历各发弹道；任一发遇障碍/越界时立即记录原样 `points[I]` 并在临时掩膜挖洞（半径 `0.5`、`fill = 0xFF`），随后截断路径至 `Istop + 1`，再扫存活实体并按无符号 `u32` `step_index` 稳定排序（无次键，C-11 已闭环）+ 首次出现去重，最后按 **`Hole` → `Death` → `FunctionResult`** 顺序输出。
  2. 执行阶段按三平台精确公式（`A=T+60`、`D=T+60+⌊I/30⌋`、`H=T+60+⌊Istop/30⌋`、`E=T+60+⌊L/30⌋`、`F=max_u32(T+1, max_i(T+120+⌊L_i/30⌋))`）延迟至精确 tick 再写回持久化掩膜与存活表；旧 `S3ArrivalHoles` 仅保留作 `GW2_SETTLE_ORDER=s3` 可选对照策略（[CONFLICTS.md](CONFLICTS.md) C-01 已三平台逐位关闭，当时的三轴回放 `647 / 647 / 647`，现值见[验证 §64](06-verification.md#64-实体移除与死亡排期)）。

〔观测〕[从求解到回合结束](06-verification.md#241-从求解到回合结束的轨迹与引用)的对照还区分了“没有路径项”和“路径项存在但没有点”。前者直接在 `T+1` 结束。后者仍设置激活刻 `T+60`，不产生末点爆炸，单独一条时在 `T+120` 结束。后者用人工注入的空点列验证。

## 6. 独立装配校验

〔逐位〕研究区的 `_scaffold::plane::simulate` 由 `re/scaffold/capi.rs` 的 `gw2_simulate` 导出。`re/tools/simulate_check.py` 用 `graphwar_curve` 处理表达式和偏移，再调用原版采点、光栅化和掩膜点测入口。5 组固定输入和 10 组种子 7 生成的输入均得到相同的首次障碍命中序号和总点数。这个比较只覆盖两项整数结果，不覆盖逐点坐标、士兵命中或整回合结算。

## 7. 结算结果与目标扫描

〔观测〕`0x3c2bc0` 接收[射击计算器](06-verification.md#240-射击计算器和路径结果)。先经 `0x4628d0` 取本回合射手，再查函数、位置、队伍并调用 `0x3c2530`。每条轨迹内部保存点列、射手编号和方向。〔推断〕点列采用 `Vec<Vector2D<f64>>`，参见[两份 Mac 原件的具名过滤和清理入口](06-verification.md#423-函数轨迹的元素类型与所有权)。〔观测〕旧分段审计曾将 Vec 的长度误认成纵坐标，`0x3c3590` 实际归约最大点数。此处采样不再补一次偏移。

〔逐位〕在 [原版联跑](06-verification.md#15-ai-结算与评分) 的输入上，`GraphwarShotResult` 是每项 32 字节的向量。`H = 1 << 63`。跳转表的序号和首机器字不能混用。

| 首机器字 | 有效负载 | 产生条件 |
|---|---|---|
| `H` | x、y 两个 f64，射手编号与点下标各 u32 | 该路径首次受阻，截断后仍包含这个点 |
| `H+1` | 目标编号和首次命中下标各 u32 | 扫描距离严格小于半径 |
| `H+2` | f64 距离、射手编号、目标编号 | 对这条轨迹未命中 |
| `H+3` | 射手编号与计数各 u32 | 开启穿障计数，包括计数为零 |
| Vec 容量 | 点数组指针、长度、射手编号、方向字节 | 最终保留的轨迹，`+28` 为 0 向右、1 向左 |

〔观测〕`0x3c3cd0..0x3c402a` 按位置表桶序跳过自己及生命表不为存活的目标。对于向右的路径，`0x3c4030..0x3c43e6` 用 `x−r` 二分定位，保留靠近射手的下端点，扫至点的横坐标大于 `x+r` 为止。向左时镜像。第一个满足 `sqrt(dx²+dy²) < r` 的点立即生成命中项。未命中时仅对扫描区间取最小值，未进入扫描时返回 `f64::MAX`。例如目标完全位于射手背后时，不能用起点至圆心距离替代这个返回值。

〔观测〕`GraphwarShotCalculator::remove_duplicate_hits` 将命中排在所有未命中距离之前，按无符号下标稳定升序排列命中。2 至 20 项走 `0x3c53da → 0x41b660`，21 项起走 `0x3c55fe → 0x460720`。`0x3c49b7..0x3c4b7b` 只对命中按目标去重。同一目标可以同时保留一条命中和其它轨迹的所有未命中距离。非空集合先查目标，重复时跳过插入。直接依赖插入的返回值会改变[实际访问次数](06-verification.md#891-命中去重何时插入目标)。〔逐位〕[对拍样本](06-verification.md#80-命中排序和去重)包括同下标、同目标、长短表切换和 `u32::MAX` 合成边界。实际采样不需要达到这个极值。穿障计数的截止点和评分见 [13-ai.md §3](13-ai.md#3-适应度评分公式)。

〔推断〕枚举的变体名按数据用途命名。以上复原覆盖计算层及 AI 调用。对局的协议生成与延迟写回仍使用 §5 所列路径，不能据此把回放未对齐的批次记为已复原。
