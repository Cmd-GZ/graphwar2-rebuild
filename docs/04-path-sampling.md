# 04 · 弹道点序列采样

核心模块：`src/graphwar_path_calculator.rs`，采样器原版地址 `0x3c2530`（Ghidra `0x4c2530`，零 `Location` 锚点，唯一调用入口为 GOT 函数指针槽 `0x9bac98`）。

## 1. 算法目的与核心流程

为了使子弹沿曲线 `y = f(x)` 或微分方程 `y' = f(x, y)` 匀速运动，采样器通过二分搜索保证相邻两个采样点的欧氏弦长近似等于步长 `step`：

```text
pts = [(x0, y0)]
x = flip ? -x0 : x0
y = y0
n = max(1, (200.0 / step) as i32)     # Rust 饱和转换

repeat at most n times:
    lo = x
    hi = x + step
    repeat at most 100 times (首次迭代不计次):
        mid = (lo + hi) / 2
        L   = hypot(mid - x, F(mid) - y)
        if not (|L - step| < 0.001):  # 严格小于；等号与 NaN 均未收敛
            if L > step or is_NaN(L): hi = mid
            else:                     lo = mid
            continue

        # 仅 Normal 模式执行半步复检；ODE 模式直接接受
        if Normal:
            mid2 = (x + mid) / 2
            L2   = hypot(mid2 - x, F(mid2) - y)
            hi   = mid2               # 比较前无条件更新 (0x3c2a0a)
            if not (L > L2):          # 汇编 ucomisd + jbe，NaN 同样走退回
                lo = x                # 退回本点基点 (0x3c2a47)
                continue

        px = flip ? -mid : mid
        if is_NaN(px) or is_NaN(F(mid)): return pts
        if |mid| > 25.0 or |F(mid)| > 15.0: return pts
        pts.append((px, F(mid)))
        x = mid; y = F(mid); break

    若 100 次二分未收敛: return pts
```

其中 `F(mid)` 的计算方式：
- **Normal 模式**：`F(mid) = eval(tokens, mid, 0.0, 0.0)`。
- **ODE 模式**：`dy/dx = eval(tokens, x, y, 0.0)`，以单步四阶龙格-库塔（RK4，`h = mid - x`）积分得到新 `y`。注意全部 7 个调用点传给求值器的第三参数（`y'`）恒为 `0.0`，因此表达式中的 `y'` 永远求值为 0。

## 2. 常量表（`.rodata` 逐位观测）

| 常量 | 值 | 出处（ELF vaddr / 编码） |
|---|---|---|
| 弦长容差 | `0.001` | `0x19fc78` |
| 点数预算分子 | `200.0` | `0x19f8c0` |
| 单点二分上限 | `100` | 指令立即数 |
| 棋盘 X 半宽 | `25.0` | `0x19fbc8` |
| 棋盘 Y 半高 | `15.0` | `0x19fd40` |
| 服务端固定步长 | `0.01` | `0x3f847ae147ae147b`（单发上限 20,000 点，对应约 200 单位弧长） |
| RK4 除数 | `6.0` | `0x19f098` |

## 3. 终止与边界条件

新点在**加入列表前**进行硬检查（任一满足即终止整条曲线，不追加坏点）：
- 越界：`|mid| > 25.0` 或 `|F(mid)| > 15.0`；
- 非法值：`px` 或 `F(mid)` 为 `NaN`；
- 二分 100 次仍未收敛。

若首个点即无法求得，曲线仅包含起点 `(x0, y0)`（哑弹）。

## 4. 半步复检细节（Normal 模式）

在 Normal 模式下，当弦长 `L` 满足容差后，程序还会检查半步点 `mid2 = (x + mid) / 2` 的弦长 `L2`：

| 指令地址 | 指令 | 语义 |
|---|---|---|
| `0x3c2a0a` | `movsd %xmm0, 0x50(%rsp)` | 在比较之前无条件置 `hi = mid2` |
| `0x3c2a47` | `movsd 0x70(%rsp), %xmm0` | 将 `lo` 重置为基点 `x` |
| `0x3c2a4d` | `jbe 0x3c2955` | 若 `!(L > L2)`（含 `NaN`），以新区间 `[x, mid2]` 继续二分 |

- **非单调搜索**：退回后区间重置为 `[x, mid2]`，可能与旧 `[lo, hi]` 不交甚至更宽，因此 `MAX_BISECT = 100` 是必要的终止保障。
- **触发规律（观测）**：当曲线在单步宽度内先远离基点再拐回（高频振荡如 `sin(60*x)`、含 `1/x` 或陡峭 sigmoid 台阶）时触发。在 112 条常规夹具上触发 0 次，但在 401 份真实回放的 741 发 Normal 射击中，有 **100 / 741（13.5%）** 至少触发一次（共 4,119 次退回）。缺少 `hi = mid2` 更新会导致 81 发真实射击半空截断。
- **ODE 模式无复检**：指令 `0x3c2840` 在容差满足后直接接受。反事实实验（`examples/half_step_probe.rs`）表明，若强行给 ODE 加上对偶半步复检，会导致 24.2%（133/550）的真实 DiffEq 射击轨迹改变（主要在 `1/x`/`tan` 极点与刚性场处），因此 ODE 分支严禁添加复检。

## 5. 验证结果与已知边界

- **逐位对拍**：在 `fixtures/path.tsv` 的 224 条真值夹具（Normal 与 ODE 各 112 条，覆盖 `flip = false/true`）以及上游 2,552 条差分测试点序列上，与原版机器码逐点逐位一致。
- **游戏外退化差异（已知）**：在 `step ≈ 49.99` 且起点紧贴 `|x| = 25`、函数在负半轴无定义（如 `ln(x)`）的极端参数下，原版提前 1 点停止；服务端 `step` 恒为 `0.01`，该组合在游戏中不可达。
- **未观测分支**：`chord2 = NaN` 在代码层面已按 `!(chord > chord2)` 与汇编 `jbe` 对齐（逐位），但在 853 例夹具与真实 Normal 射击中触发 0 次，尚无运行时样本。

复跑命令：

```bash
cargo test --offline --test golden
cargo test --offline --test half_step
cargo run --offline --release --example half_step_probe
```
