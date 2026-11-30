# 08 · 棋盘坐标系、障碍掩膜与碰撞判定

涉及模块：`src/graphwar_plane.rs`、`src/graphwar_obstacle_manager.rs`、`src/plane.rs`。本文一律使用 **ELF 虚拟地址（vaddr）**（Ghidra 地址 = vaddr + `0x100000`）。

## 1. `graphwar_plane.rs` 核心函数清单

| ELF vaddr | 角色 / 符号名 | 证据等级 |
|---|---|---|
| `0x4b5df0` | `GraphwarPlane::draw`（`:84`，含 50.0 / 30.0 网格常量） | 观测 |
| `0x4b7a70` | `GraphwarPlane::ready`（`:218`） | 观测 |
| `0x4b83f0` | `GraphwarPlane::process`（`:254`） | 观测 |
| `0x4be3e0` | `GraphwarPlane::obstacle_partial_update_event`（`:174`，坐标→方框） | 观测 |
| `0x4b2260` / `0x4b23e0` / `0x4bc6b0` / `0x4bcab0` | 4 个 gdext 注册/初始化胶水（共享 Location `:68:1`；具体方法级配对见 [CONFLICTS.md](CONFLICTS.md) C-10） | 观测（集合）/ 推断（配对） |
| `0x4bc490` / `0x4bc860` | 属 `graphwar_plane.rs`（Location `:33:10` / `:179:1`），方法名未定 | 观测（归属）/ 未知（方法名） |

## 2. 棋盘尺寸与游戏单位 ↔ 像素变换

`GraphwarPlane::draw`（`0x4b5df0`）按 **50 × 30** 划分网格，与采样器边界 `|x| ≤ 25`、`|y| ≤ 15` 完全吻合。
局部刷新函数 `0x4be3e0`、掩膜光栅化 `0x3f11e0` 与单点测试 `0x3f15b0` 三处使用完全同构的仿射变换（常量 `(50.0, 50.0)` 位于 `.rodata 0x19ce00`，观测）：

```text
px   = x * 1000.0 / 50.0 + 500.0 = 20.0 * x + 500.0
py   = y * 1000.0 / 50.0 + 300.0 = 20.0 * y + 300.0
r_px = size * 20.0
```

| 参数 | 值 | 说明 |
|---|---|---|
| 掩膜画布尺寸 | `1000 × 600 px` | 中心 `(500, 300)` |
| 缩放比例 | `20 px / 游戏单位` | `x ∈ [-25, 25] → [0, 1000]`，`y ∈ [-15, 15] → [0, 600]` |
| 坐标取整 | 向零截断 | 例如 `x = -0.05` → `499.0` → 像素 `499` |
| 扩展内 y 轴方向 | 不翻转（`y` 增大则 `py` 增大） | 屏幕上下朝向由渲染变换/场景节点决定（`AxisDrawer::draw` 使用 `scale = (W/50, -W/50)`） |

## 3. 障碍位图掩膜与碰撞判定

障碍碰撞**不是几何求交，而是位图查表**。掩膜是一块 600,000 字节的一维数组（`1000 × 600`）：
- `0xFF` = 空（可通行）；
- 非 `0xFF` = 被障碍占据（含抗锯齿边缘的渐变覆盖率值，因此不能用 `== 0x00` 判定）。

### 3.1 单点碰撞测试（`GraphwarObstacleManager::is_obstacle`，`0x3f15b0`）

核心指令（`0x3f1697`）：

```asm
cmp byte ptr [rax + rdi], 0xff   ; rdi = py * 1000 + px
setne al                         ; != 0xFF 判命中
```

- **越界处理**：`col > 999` 或 `row > 599`（`0x3f166b` / `0x3f1673`）直接返回 `true`（画布外一律算阻挡）。
- **对局内联**：开火结算函数 `0x3c2bc0` 并不直接调用 `0x3f15b0`，而是将同一套 `1000/50/500` 换算与字节查表内联了 6 处。`0x3f15b0` 的 9 个直接调用点全部位于关卡构造（`place_entity`、`calculate_paths`、`setup_level_2/4/7/12`）和粒子碰撞（`effect_drawer::step_effect`）。
- **逐位对拍**：`tools/mask_api_check.py` 使用 unicorn 直接调用 `0x3f15b0` 测试 300 个随机点（含越界），差异为 0（逐位）。

### 3.2 圆形光栅化与抗锯齿（`0x3f11e0`）

自由函数签名：`fn(x: f64, y: f64, size: f64, mask_ptr: *mut u8, mask_len: usize, fill: u8)`。与原版机器码逐字节对拍 6 组用例全 0 差异（逐位）：

1. **实心圆硬填**：`r = (size * 20.0) as i32`；对 `dy ∈ [-r, r]`，半宽 `hw = floor(sqrt(r² - dy²))`（经 frida 活体实测 `0x9302b0` 为 `floor`，非负输入与截断等价），将 `[px - hw, px + hw]` 钳至 `[0, 999]` 并写入 `fill`。
2. **抗锯齿边缘环**：对满足 `dx² + dy² ≤ (r + 1)²` 且 `|dx| > hw` 的外圈像素，按 `coverage = |dist - r|` 混合：`new = (1 - coverage) * fill + old * coverage`（钳至 `[0, 255]`）。

### 3.3 障碍摧毁的真实机制：挖洞而非移除

通过 frida 挂钩 `0x3f11e0` 统计单局 28 次调用（观测）：
- `fill = 0x00`（20 次）：绘制初始障碍；
- `fill = 0xFF`（8 次）：在命中坐标处以固定半径 **`r = 0.5`** 擦除圆洞。

因此障碍被击中时不会整块消失，而是在爆炸停点以 `fill = 0xFF, r = 0.5` 反向光栅化出一个圆洞，这与协议中 `QueueDestroyObstacle.radius` 恒为 `0.5` 完全一致。

## 4. 掩膜的持有者与生命周期

静态与指令级复核（`tools/unknowns_report.py --only mask`，观测）确认掩膜**不存在每帧重建**：

- **持有者**：`GraphwarObstacleManager` 字段 `self + 0x18` 指向 `ArcInner<Mutex<Vec<u8>>>`（`+0x00` strong、`+0x08` weak、`+0x10` Mutex 锁字、`+0x14` poison 标志、`+0x18` cap、`+0x20` ptr、`+0x28` len = `600,000`）。`0x3f15b0` / `0x3f17a0` / `0x3f1b30` 均经同一套 `lock cmpxchg [r15+0x10], ecx` 序列取锁。
- **创建（一次性）**：`GraphwarGameClient::new`（`0x517690`）与服务端线程（`0x4500c0`）调用 `0x3f2360`（`obstacle_manager` 构造）→ `0x523020`（`alloc(600000)` + `memset(0xFF)`）。
- **整表铺设**：关卡构造 `0x466c40` → `0x3f1e50` → 逐条调用 `0x3f17a0` 光栅化障碍。
- **对局增量更新**：事件分派器 `0x3e2830` 处理添加障碍（`0x3e414c → 0x3f17a0`）与即时挖洞（`0x3e43b1 → 0x3f1b30`）；订阅 `tick_event` 后由 `0x3f1d30` 在到期 tick 调用 `0x3f1b30` 应用排队挖洞。

## 5. `GraphwarPathCalculator::calculate_paths`（`0x467530`）

`0x467530`（Ghidra `0x567530`，5,408 B，含 `graphwar_path_calculator.rs` 全部 9 个 `Location` 锚点）按 `0.5 * idx + 0.25` 网格（100 × 60 格，每格 10 px）调用 `is_obstacle`、`get_position` 和 `get_all_positions`。

- **调用面穷举（观测）**：全可执行段与重定位表扫描确认该函数有且仅有 **17 个直接调用点、0 个函数指针槽**——1 个来自 `GraphwarLevelGenerator::generate_level`（`0x4661a0`），16 个来自战役 `setup_level_N`（除 0/1/3/12/16 关外）。
- **结论**：该函数**专用于关卡构造与连通性/可达性校验，完全不在对局开火路径上**，不负责子弹碰撞检测。

## 6. 仍未确定的细节

1. `0x4be3e0` 检查的实体 tag `0x28` / `0x29` 的精确语义（推断对应 `AddObstacle` / `DestroyObstacle`，待逐指令闭环）。
2. `0x3f1e50`（按列表铺障碍）自身不含 `memset` 清零循环，若在同一 manager 上重开新局，掩膜清零发生在哪一处调用点尚未定位（推断由外部重建或另行重置）。
3. `calculate_paths`（`0x467530`）内部是“线段通视”还是“格图洪水填充/连通分量”，需读完 `0x467c2d` 之后的完整循环确认（推断）。
