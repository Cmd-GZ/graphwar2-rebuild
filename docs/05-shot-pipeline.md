# 05 · 开火与结算全链路

主控模块：`src/graphwar_shot_calculator.rs`（开火结算主函数 `0x3c2bc0`，约 12 KB）与 `src/graphwar_shot_calculator/settle.rs`。本文按时间顺序串联从玩家提交表达式到产生协议事件的完整流程。

## 1. 单次开火流程

```text
① 输入文本 "sin(x)"
   │  graphwar_function_input.rs    去空格 + 28 条死键折叠（观测）
   ▼
② 前缀 token 列表
   │  math_function.rs @0x4ed670    解析 + 常量折叠 @0x4eb830（逐位）
   ▼
③ 修正常数与函数串重写（仅 Normal 模式）
   │  graphwar_shot_calculator.rs   取射手坐标 @0x3c2f20；计算 c = y0 - f(±x0) @0x3c5f70
   │                                拼装修正文本 "f(x) + c"（3 位小数）并重解析（逐位）
   ▼
④ 等弦长点序列采样
   │  graphwar_path_calculator.rs   经 GOT 槽 0x9bac98 间接调用 0x3c2530，step = 0.01（逐位）
   ▼
⑤ 障碍掩膜截断与挖洞
   │  graphwar_obstacle_manager.rs  内联变换 px=20x+500, py=20y+300 查 1000×600 掩膜；
   │                                命中障碍即停并在停点以 fill=0xFF, r=0.5 挖洞（逐位）
   ▼
⑥ 实体命中扫描（在保留路径前缀上）
   │  graphwar_shot_calculator.rs   遍历存活士兵与靶子，按 ID 排除射手（0x3c4452/0x3c3e81）；
   │                                严格 distance < radius（回放恒 0.5）判死，子弹穿过不停止（观测/逐位）
   ▼
⑦ 生命排队与协议事件广播
   │  graphwar_life_manager.rs      产出 FunctionInfo / FunctionPoints / LifeQueuedDeath /
   │  graphwar_game_state_manager   EffectInfo / QueueDestroyObstacle / FunctionActive（观测）
   ▼
⑧ 回合末胜负与靶子复原检查
      graphwar_game_state_manager   0x4759f0 校验回合上限与两队存活，必要时复原靶子或进入 EndingGame（逐位）
```

## 2. 修正常数 `c`（仅 Normal 模式）

为保证曲线必然从开火士兵站立点 `(x0, y0)` 出发，游戏自动计算竖直平移量：

```text
x0' = flip ? -x0 : x0
c   = y0 - f(x0')
```

- **实现方式**：GW2 将函数改写成字符串 `"f(x) + c"` 后重新解析（`0x3c5c50`），因此精度受浮点格式化影响。界面右下角 `OffsetLabel` 显示该常数（保留 3 位小数，如 ` + 0.591`）。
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

- **当前 master 默认实现（`S3ArrivalHoles`，`src/game.rs::Match::fire_functions`）**：
  1. 第一遍在批初掩膜拷贝上解算全部弹道，得到各发到停点的弧长作为到达序；
  2. 第二遍按到达序逐发重解，每发命中障碍后立即在工作掩膜拷贝上挖洞（半径 `0.5`、`fill = 0xFF`），避免重复混合写入持久化掩膜 `self.mask`。
  3. 仅在 `shots.len() >= 2` 时启用；单发 `Match::fire` 与顺序回合制完全不受影响。
- **跨平台分歧说明**：Windows 2.0.60 DLL 的 `calculate_shot_results` 指令显示其外层按采样点索引交错推进、内层按回合函数顺序遍历（`SampleInterleaved`，已在 `src/graphwar_shot_calculator/settle.rs::resolve_points_interleaved` 中实现为可选策略），但将该整包时序直接并入 master 会导致冻结回放三轴命中从 647 降至 604。该分歧已登记至 [CONFLICTS.md](CONFLICTS.md) C-01。

## 6. 独立装配校验

开火模拟原语（`src/graphwar_shot_calculator::simulate` / C ABI `gw2_simulate`）串联了采点、光栅化与掩膜点测三块逐位验证的积木，经 `tools/simulate_check.py` 与原生机器码组合对拍 15 组用例（含 Normal/ODE/flip 与真实障碍命中），命中序号与点总数全部一致（逐位）。
