# 11 · 关卡障碍生成算法

核心模块：`src/graphwar_level_generator.rs` 与 `src/graphwar_level_generator/tables.rs`。随机源与非确定性分析见 [12-rng.md](12-rng.md)，21 关具体配置参数见 [10-campaign.md](10-campaign.md)。

## 1. 仅存在两种障碍生产者

对 `place_obstacle`（`0x3f17a0`）全 `.text` 的 `call rel32` 扫描共定位到 5 个调用点（观测）：

| 调用点 | 所属函数 | 角色 |
|---|---|---|
| `0x3e414c` | `0x3e2830` | 网络事件分派器（处理 `AddObstacle`） |
| `0x3f1f4a` | `0x3f1e50` | **生产者 1：随机散布生成器** |
| `0x49f29a` / `0x49f44a` / `0x4a5f5a` | `0x49f1c0` / `0x49f370` / `0x4a5e80` | **生产者 2：中心单障碍生成器**（同一算法的 3 份拷贝） |

- **中心单障碍公式（逐位）**：清空掩膜 → `u = (next_u64() >> 11) * 2^-53` → 在原点 `(0.0, 0.0)` 放置半径 `r = u * 5.0 + 3.0`（范围 `[3.0, 8.0)`）的单个障碍。
- **已否证的误读（`0x4ea6dc` 并非第三种关卡模式）**：`0x4ea6dc` 实为跳转表分派器 `0x4ea690`（28+ 个 case）的 case 0，输出 80 条（64 外圈 + 16 内圈）48 字节不含半径的极坐标记录，从不调用 `place_obstacle`，不修改障碍掩膜，唯一调用点 `0x3cb184` 属于资源/粒子动画侧（观测）。

## 2. 随机散布公式与 Ziggurat 正态采样

随机散布生成器（`0x3f1e50`）使用 `rand::distributions::StandardNormal` 的 Ziggurat 正态采样器（`0x4625b0`，Ghidra `0x5625b0`，含标志性常量 `R = 3.654152885361009`）与 `[0, 1)` 均匀采样组合生成障碍：

```c
n = (int)trunc(normal() * 7.0 + 15.0);   // 障碍总数
if (n <= min_count) n = min_count;       // 关卡下限钳位

for i in 0..n:
    r = max(normal() * 1.6 + 2.6, 0.8);  // 半径（下限 0.8）
    u = (next_u64() >> 11) * 2^-53;      // [0, 1) 均匀
    x = (2.0 * r + 25.0) * (2.0 * u - 1.0);
    v = (next_u64() >> 11) * 2^-53;
    y = (2.0 * r + 15.0) * (2.0 * v - 1.0);
    place_obstacle(r, ctx, x, y);
```

- **两张 Ziggurat 常量表**：已从 `.rodata` 原样导出到 `src/graphwar_level_generator/tables.rs`：
  - `ZIG_NORM_X`（257 个 `f64`）：文件偏移 `0x25b428`；
  - `ZIG_NORM_F`（257 个 `f64`）：文件偏移 `0x25ac20`。
- **调用链（观测）**：通过 hook libc `send` 捕获的稳定生成到广播栈为 `0x90ab4f`（线程入口）→ `0x43b6cb` → `0x438876` → `0x451be5` → `0x3d3730` → `0x3d21f5` → `0x3f1d85`（生成循环）→ `0x45a60c` → `0x3d8d2b` → `0x45d404` → `0x8f46c3`（发送封装）。

## 3. 逐位端到端验证与已知边界

- **端到端验证（逐位）**：使用 `tools/capture_rand_values.js` 挂钩 `0x47f700`（`next_u64`）记录某局前 120 个随机输出（`fixtures/levelgen_draws.txt`）及同局真实 `AddObstacle` 报文（`fixtures/levelgen_obstacles.txt`）。从随机流第 3 项起（前 3 项被它处消费）运行 `src/graphwar_level_generator::generate`，**全部 13/13 个障碍的 `x`、`y`、`r` 均与真实报文 `f64::to_bits()` 逐位相等**。
- **未观测边界**：Ziggurat 末桶 `i == 255` 在理论实现中需要索引 `ZIG_NORM_F[i + 2]`（超出 257 项表长），真机与夹具均未触发该桶；我方实现遇此边界选择重抽并在代码注释中标明（未知）。另外 `normal()` 尚未单独经 unicorn 对 `0x4625b0` 做 `i == 0` 尾部孤立对拍，端到端 13/13 为现行主要验证依据。

复跑命令：

```bash
cargo test --offline --lib graphwar_level_generator
```
