# 04 · 弹道点序列采样

〔观测〕`src/graphwar_shot_calculator.rs` 的 `GraphwarShotCalculator::calculate_function` 对应 Linux `0x3c2530`（Ghidra `0x4c2530`）和 Android `0x3b5374`。Linux 从 `0x3c30c1` 通过 GOT 槽 `0x9bac98` 调用它。函数自身无 `Location` 锚点。关卡连通性检查 `0x467530` 归 `GraphwarPathCalculator`。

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
    if ODE: k1 = eval(tokens, x, y, 0.0)
    repeat at most 100 times (包含第一次):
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
- **ODE 模式** 以四阶龙格-库塔（RK4，`h = mid - x`）求候选纵坐标。每个新点只求一次 `k1`，每次二分重算 `k2、k3、k4`。两个模式合计六处顶层调用的第三个数值参数 `dy` 恒为正零，因此表达式中的 `y'` 读到零。〔逐位〕见[验证 §39](06-verification.md#39-轨迹采样与函数修正)。

## 2. 常量表（`.rodata` 逐位观测）

| 常量 | 值 | 出处（ELF vaddr / 编码） |
|---|---|---|
| 弦长容差 | `0.001` | `0x19fc78` |
| 点数预算分子 | `200.0` | `0x19f8c0` |
| 单点二分上限 | `100` | 指令立即数 |
| 棋盘 X 半宽 | `25.0` | `0x19fbc8` |
| 棋盘 Y 半高 | `15.0` | `0x19fd40` |
| 服务端固定步长 | `0.01` | `0x3f847ae147ae147b`（最多 20,000 个新点，含起点最多 20,001 点） |
| RK4 除数 | `6.0` | `0x19f098` |

## 3. 终止与边界条件

新点在**加入列表前**进行硬检查（任一满足即终止整条曲线，不追加坏点）：
- 越界：`|mid| > 25.0` 或 `|F(mid)| > 15.0`；
- 非法值：`px` 或 `F(mid)` 为 `NaN`；
- 二分 100 次仍未收敛。

〔观测〕起点进入空向量后才检查后续点。首个新点没有通过检查时，仅返回起点。普通模式的空前缀树按零函数求值，微分方程模式的空树按零导数积分。实战中还要经过函数管理器，`room_cycle_truth.jsonl` 的 `empty` 一例先发出 `" + 0.000"`，`timeout_ode` 一例保留空串。两者都产生水平点列。

## 4. 半步复检细节（Normal 模式）

在 Normal 模式下，当弦长 `L` 满足容差后，程序还会检查半步点 `mid2 = (x + mid) / 2` 的弦长 `L2`：

| 指令地址 | 指令 | 语义 |
|---|---|---|
| `0x3c2a0a` | `movsd %xmm0, 0x50(%rsp)` | 在比较之前无条件置 `hi = mid2` |
| `0x3c2a47` | `movsd 0x70(%rsp), %xmm0` | 将 `lo` 重置为基点 `x` |
| `0x3c2a4d` | `jbe 0x3c2955` | 若 `!(L > L2)`（含 `NaN`），以新区间 `[x, mid2]` 继续二分 |

- **非单调搜索**：退回后区间重置为 `[x, mid2]`，可能与旧 `[lo, hi]` 不交甚至更宽，因此 `MAX_BISECT_STEPS = 100` 是必要的终止保障。
- **触发规律（观测）**：当曲线在单步宽度内先远离基点再拐回（高频振荡如 `sin(60*x)`、含 `1/x` 或陡峭 sigmoid 台阶）时触发。在 112 条常规夹具上触发 0 次，但在 401 份真实回放的 741 发 Normal 射击中，有 **100 / 741（13.5%）** 至少触发一次（共 4,119 次退回）。缺少 `hi = mid2` 更新会导致 81 发真实射击半空截断。
- **ODE 模式无复检**：指令 `0x3c2840` 在容差满足后直接接受。反事实实验（`examples/half_step_probe.rs`）表明，若强行给 ODE 加上对偶半步复检，会导致 24.2%（133/550）的真实 DiffEq 射击轨迹改变（主要在 `1/x`/`tan` 极点与刚性场处），因此 ODE 分支严禁添加复检。

## 5. 验证结果与已知边界

- **逐位对拍**：在 `fixtures/path.tsv` 的 224 条真值夹具（Normal 与 ODE 各 112 条，覆盖 `flip = false/true`）以及上游 2,552 条差分测试点序列上，与原版机器码逐点逐位一致。
- 〔逐位〕`sqrt(0.004-x)` 从 `(0, 0.04841)` 以 `step = 0.01` 采样，第一次尝试的 `x = 0.005` 无定义，缩小上界后在 `x = 0.0025` 接受第一个新点，含起点共 6 点。全步求值遇到 `NaN` 时仍可重试。
- 〔逐位〕`sqrt(x-0.003)` 从 `(0, 0.036061)` 用相同步长采样。`x = 0.005` 的弦长通过容差，半步 `x = 0.0025` 的弦长为 `NaN`。Linux `0x3c2a43` 和 Android `0x3b567c` 直接读到该值，退回后最终只保留起点。两例均是直调采样器，跳过了普通对局的文本修正。
- 〔观测〕早期记录在 `x0 = -24.99`、`step = 49.99` 时给出 `ln(x)` 差一个点。补明 `y0 = 0` 复测，两平台原版和当前实现均为 1 点，半步弦长为 `NaN`。同参数 `sin(x)` 为 2 点，镜像方向同样成立。〔未知〕原记录的纵坐标和一次性脚本未保留，无法断言历史差异的唯一成因。

复跑命令：

```bash
.reference/venv/bin/python re/tools/sampler_oracle.py --check
cargo test --offline --lib _scaffold::sampler
cargo test --offline --test golden
cargo test --offline --test half_step
cargo run --offline --release --example half_step_probe
```
