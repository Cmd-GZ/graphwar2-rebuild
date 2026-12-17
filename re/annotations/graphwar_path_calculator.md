# Reverse-Engineering Annotations: `src/graphwar_path_calculator.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_path_calculator.rs`)
- **Current location**: `src/graphwar_path_calculator.rs`
- **Migrated comment lines**: 30 full-line comments (12 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L3`

```rust
//! 关卡连通性探查。Linux 0x467530 和 Android 0x3dca1c 均从位置与障碍表建格。
//! 曲线采样在 `graphwar_shot_calculator::GraphwarShotCalculator::calculate_function`。
//! 归属和双架构调用记录见 docs/06 §39。
```

## Item & Inline Reverse-Engineering Comments

### `L5`

```rust
// 为旧版离线工具保留导入路径。
```

### `L10` — struct GraphwarPathCalculator

```rust
/// 原版关卡验收用的路径探查器；无持久状态。
```

### `L15–L37` — fn calculate_paths(
- Scope: `impl GraphwarPathCalculator`

```rust
/// 计算 `实体 id → 可探查到的实体 id 列表`。
///
/// **观测**：Linux `0x467530`（FDE 到 `0x468a47`），arm64 `0x3dca1c`。
/// 两平台均先 `get_all_positions`，逐 id `get_position`，以
/// `((x+x) as i32, (y+y) as i32)` 建 `HashMap<(i32,i32),u32>`。
/// **不是 floor**：负坐标也向零截断；同格覆盖，最后一个 id 留在格表。
/// 每个起点重新建格表，遍历顺序沿用位置管理器的散列序（同格胜出 id
/// 跨进程不确定，未固定原版哈希种子，**未知**）。
///
/// 探查是 `Vec::pop` 的 LIFO（x86 `0x467ba4`），入栈即标记访问。
/// 先依次压 `(0,1)`、`(0,-1)`；仅当 `x >= 起点.x` 压右邻格，
/// `x <= 起点.x` 压左邻格（x86 `0x467ec0` / `0x46810c`）。因此
/// 离开起点列后**不能横向折返**，不能替换成普通四向 BFS。
/// 障碍探针是格中心 `(gx*0.5+0.25, gy*0.5+0.25)`，只采一点，
/// 不采边/圆周。边界由 `is_obstacle` 的界外命中终止；无障碍时通常为
/// 100×60 个可扩展格，**不是**另有一个固定尺寸网格数组。
///
/// **观测**：实体记录在障碍判断/扩展之后（x86 `0x468360`），所以
/// 被挡的边界格也能记录实体；含起点自己。返回为 48 B HashMap，值为
/// Vec<u32>（x86 `0x467b22` 的入表及 `0x46860e` 的返回拷贝）。
/// 0x467554 经容器 Weak 取位置表。每个起点再经 0x467680 / 0x46769b
/// 读取位置与障碍管理器。默认开局的路径表在 0x468639 取样，
/// 见 `tools/level_generator_oracle.py`。其他拓扑的合成用例为回归保护。
```

### `L155` — `mod path_grid_tests > fn lifo_order_and_obstructed_frontier_are_preserved()`

```rust
// 原版先推上、下、右、左，后进先出。被挡格仍登记实体。
```

### `L166` — `mod path_grid_tests > fn horizontal_backtracking_is_not_general_connectivity()`

```rust
// 普通四向连通，但到终点必须先右行两格、上行、再左行。
```
