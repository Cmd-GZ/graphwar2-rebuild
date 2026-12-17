# Reverse-Engineering Annotations: `src/graphwar_level_generator.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_level_generator.rs`)
- **Current location**: `src/graphwar_level_generator.rs`
- **Migrated comment lines**: 399 full-line comments (208 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L21`

```rust
//! 关卡地形与实体布局。控制流和采样证据见 docs/11-levelgen.md。
//!
//! 〔观测〕Linux 0x3f1e50 随机散布公式。
//!
//! ```text
//! n = max(trunc(normal() * 7.0 + 15.0), min_count)
//! 每个障碍：
//!   r = max(normal() * 1.6 + 2.6, 0.8)     // 半径，下限 0.8
//!   u = (next_u64() >> 11) * 2^-53
//!   x = (2r + 25.0) * (2u - 1.0)
//!   v = (next_u64() >> 11) * 2^-53
//!   y = (2r + 15.0) * (2v - 1.0)
//! ```
//!
//! Android 0x43b9d4 的符号保留 rand_distr::Normal。Ziggurat 采样会在
//! 拒绝时继续取随机字。给定随机流的对照见 tools/scatter_platforms.py。
//!
//! [`generate`] 和 [`generate_center`] 供离线查询，运行时由
//! [`GraphwarLevelGenerator::generate_terrain`] 清表并散布。
//! Linux 0x4ea690 的 80 条记录是爆炸粒子，见
//! [`EffectData::new`](crate::effect_drawer::particles::EffectData::new)。
```

## Item & Inline Reverse-Engineering Comments

### `L40` — struct Obstacle

```rust
/// 一个障碍。
```

### `L48` — fn generate(next: &mut dyn FnMut() -> u64, min_count: i32) -> Vec<Obstacle>

```rust
/// 生成一关。`min_count` 是个数下限（游戏里由调用方传入）。
```

### `L53–L56` — fn generate_center(next: &mut dyn FnMut() -> u64) -> Vec<Obstacle>

```rust
/// "中心单障碍"模式（`FUN_0059f370`，见 `docs/72`）。
///
/// 整关**只有 1 个障碍**，位置固定在原点，半径 `u*5.0 + 3.0 ∈ [3, 8)`。
/// 只消耗 1 次随机数——比散布模式省得多，这也是它容易认出来的特征。
```

### `L70–L73` — struct GraphwarLevelGenerator

```rust
/// Linux 0x4747a5..0x4747d2 构造地形生成器。先克隆容器 Weak，随后
/// 克隆 GSM+0xd8 的事件队列 Rc，写入栈上相邻两字。0x47484b 将首地址作为
/// 0x466d20 的第一个参数，0x466d40 读第二字，0x466e20 等以首字查找模块。
/// 两个字段有指令依据，16 字节总长为推断，未见独立堆分配。
```

### `L81–L94` — fn generate_level_custom(
- Scope: `impl GraphwarLevelGenerator`

```rust
/// 原版 `generate_level_custom`：Linux **`0x466d20`** / arm64 **`0x3dc29c`**。
///
/// **观测**（两平台指令闭环）：开启队列缓冲，清掉旧缓冲，再调用地形闭包；
/// 每份地形最多 **5** 次布局尝试（x86 `0x466e10`、arm64 `0x3dc360`）。
/// 每次先清空位置表，按士兵管理器的迭代顺序放士兵，再按靶子管理器顺序放靶子。
/// `place_entity == true` 是放置失败，立即重排；全放完才调用验收闭包。
/// 验收 false 同样重排。第 5 次失败后清缓冲并重生地形，**无全局重试上限**。
/// 布局重试之间不清缓冲：同一份地形的失败尝试仍留有 PosInfo。
/// 成功后 `send_buffer`（x86 `0x4671e1`）然后关闭缓冲。
///
/// 两组实参均为带 vtable 的拥有型闭包。0x466d62、0x466d6b 读取 +32 槽，
/// 0x4671fe..0x467257 先释放验收闭包，再释放地形闭包。Box<dyn FnMut> 为
/// 对应的源码表达〔推断〕。地形与位置事件直接进入同一个队列。
/// 随机字流作为额外入参，允许按原版 0x47f700 的返回值依次重放。
```

### `L104` — inline: `terrain(next);`

```rust
// 0x466dee
```

### `L111` — `impl GraphwarLevelGenerator > fn generate_level_custom(`

```rust
// 0x466f3c / 0x467059。两张表的实际遍历顺序影响随机字分配。
```

### `L130` — inline: `queue.send_buffer();`

```rust
// 0x4671e1
```

### `L131` — inline: `queue.set_buffering(false);`

```rust
// 0x4671f1
```

### `L138–L151` — fn generate_level(&self)
- Scope: `impl GraphwarLevelGenerator`

```rust
/// 原版默认 `generate_level`（arm64 **`0x3db780`**）串联两条闭包。
///
/// **观测**：地形闭包 arm64 `0x3dc138` 把 **5** 传给障碍生成；验收闭包
/// arm64 `0x3db8a8` / Linux **`0x4661a0`** 调路径探查并检查队伍可达性。
/// Linux 0x4747d7..0x474856 和 macOS 2.0.60 均在 setup_and_start_game
/// 内构造两条闭包后直接调 generate_level_custom。Android 0x4aa914 和
/// macOS 2.0.53/54 保留独立方法，见 tools/campaign_callbacks.py。
///
/// 验收先要求每个有队伍的路径表项能到达**全部**异队士兵（靶子不加入这两组
/// 士兵名单）。若两队士兵数相同，还统计两队各自的有向队内可达对数，包含
/// 自己；要求 `abs(a-b) <= max(a,b)/100`（整数除法，arm64 `0x3dbdf0`，
/// `csel ...,lo` 选择较大值；x86 `0x4668ff` 的 `cmova` 交叉确认）。
/// 不同人数时跳过平衡检查。无队伍的实体跳过；未建路径表项不补造失败项。
/// 事件经 `generate_level_custom` 进入共享队列。整体 **观测**。
```

### `L157` — fn generate_level_with_rng(&self, next: &mut dyn FnMut() -> u64)
- Scope: `impl GraphwarLevelGenerator`

```rust
/// 允许对拍器在每次取字时检查 Weak 计数并重放指定的地形和布阵。
```

### `L159–L160` — `impl GraphwarLevelGenerator > fn generate_level_with_rng(&self, next: &mut dyn FnMut() -> u64)`

```rust
// 0x4747fe 捕获生成器本身。0x474807..0x47483a 单独克隆 Weak，验收
// 闭包借用它，直到 0x47485b 在两条闭包释放之后再减少弱引用。
```

### `L185` — fn accept_level_paths(
- Scope: `impl GraphwarLevelGenerator`

```rust
// 默认验收闭包的纯表部分。不是新增的原版独立函数边界。
```

### `L220–L221` — fn generate_terrain(
- Scope: `impl GraphwarLevelGenerator`

```rust
/// Linux 0x466c40，0x466c57 查表，0x466c6f 可变借用，0x466c80 转发。
/// 0x466ca1 释放按值传入的容器 Weak。下限不影响首个正态样本的消耗。
```

### `L233–L292` — fn place_entity(&self, id: u32, next: &mut dyn FnMut() -> u64) -> bool
- Scope: `impl GraphwarLevelGenerator`

```rust
/// 原版 `GraphwarLevelGenerator::place_entity`（**`0x465a70`**，FDE `0x465a70..0x46619c`
/// = **1 836** B；arm64 `0x3dafc0` = 1 984 B，`.symtab` 真名
/// `graphwarrust::graphwar_level_generator::GraphwarLevelGenerator::place_entity`）。
///
/// 给实体 `id` 在**它所属队伍那一侧**找一个"不贴别的实体、不压障碍"的落点，写进位置表。
/// 逐位样本和短路顺序来自 `tools/level_generator_oracle.py`，固定随机字流，sincos 由本机提供。
///
/// # 返回值（三条出口，全部逐指令读出）
///
/// | 出口 | 返回 | 指令 |
/// |---|---|---|
/// | 写表成功 | **`false`** | `0x465fb1 xor ebx,ebx` |
/// | `get_team` 返回 `None`（判别字节 = 2） | **`false`** | `0x465ae9 cmp al,2` / `0x465aeb je 0x465f8e`（跳进上面那条 `xor ebx,ebx` 的块，**一次随机数都不取**） |
/// | 100 次都没找到 | **`true`** | `0x465b10 cmp eax,0x64` / `0x465b13 je 0x465f05` → `0x465f2b mov bl,1` |
///
/// 所以这个 `bool` 的语义是「**放弃**」而不是「放成功」：唯一调用者
/// `GraphwarLevelGenerator::generate_level_custom` 在 `0x466fe1` 调它之后，
/// `0x466ff0 test al,al` / `0x466ff2 je 0x466fa0` ⇒ **返回 `false` 才继续放下一个 id**，
/// 返回 `true` 就直接跳出这个循环。（调用者自己的 FDE 起点写成裸地址会让 `P2` 把它贴到本
/// 函数上——`function_coverage.py` 的既有行为，实测过，所以这里只写名字不写地址。）
///
/// # 坐标公式（两个独立随机数，顺序固定：先 x 后 y）
///
/// ```text
/// t1 = (next_u64() >> 11) as f64 * 2^-53          ; 0x465b4b shr / 0x465b57 mulsd [0x19f578]
/// |x| = t1 * 23.0 + 1.0                            ; 0x465b5f mulsd [0x19f120]=23.0 / 0x465b67 addsd [0x19f570]=1.0
/// t2 = (next_u64() >> 11) as f64 * 2^-53          ; 0x465ba2 shr / 0x465bae mulsd [0x19f578]
///  y = (t2 + t2) * 14.0 + (-14.0)                ; 0x465bb6 addsd / 0x465bba mulsd [0x19f7f0]=14.0
///                                                 ; 0x465bc2 addsd [0x19fbe8]=**-14.0**
/// x = if team == Team1 { -|x| } else { |x| }      ; 0x465bd3 test r13b,r13b / 0x465bde xorpd [0x19e690]=符号位
/// ```
///
/// `0x19fbe8` 小端 `0000000000002cc0` 即 `-14.0`，y 的区间为 [-14, 14)。
/// 当两个字均为 1<<63 时，0x465f85 记录的 Team1 出生点为 (-12.5, 0.0, 0.5)。
///
/// # 两重筛选
///
/// 1. **不贴别的实体**（`0x465c32 get_all_positions` → 逐个 `0x465ca4 get_position`）：
///    `0x465ccb/0x465cd1 subsd` 求 `dx, dy` → `0x465cda` 调 `slot 0x9baca8 → 0x887090`
///    （**六条指令**：`mulsd xmm0,xmm0` / `mulsd xmm1,xmm1` / `addsd xmm1,xmm0` /
///    `xorps` / `sqrtsd` / `ret` ⇒ 朴素 `sqrt(dx²+dy²)`，**不是** libm `hypot`）→
///    `0x465ce9 addsd [0x19f6d0]=0.5` / `0x465cf1 addsd [0x19f190]=2.0` 得到
///    `p.radius + 0.5 + 2.0` → `0x465cf9 ucomisd` + `0x465cfd jbe`：
///    **`距离 >= radius+2.5` 才放过**（跳过继续看下一个）；`<` 就直接**整轮重试**
///    （`0x465d03` 起释放 → `0x465d42 jmp 0x465b0e`）。全部候选都放过才进下一步。
/// 2. **不压障碍**（16 个角度 × 3 个探针）：`i = 0,2,4,…,30`（`0x465eb8 add r15d,2` /
///    `0x465ebc cmp r15d,0x20`），每个角 `ang = (i as f64) * π * 0.0625`
///    （`0x465e03 cvtsi2sd` / `0x465e08 mulsd [0x19fdc8]=π` / `0x465e10 mulsd [0x19fb60]=0.0625`）
///    → `0x465e28 call *slot 0x9bbed0`（= `sincos@GLIBC_2.2.5`）→ 三个探针
///    `base + k·(cos,sin)`，`k = 0.25 / 0.5 / 1.0`（`0x465e4c mulpd [0x19ca70]=(0.5,0.5)` 两次，
///    `0x465e78 addpd` 出一倍、`0x465e5d` 出半倍、`0x465e65` 出四分之一倍），
///    每个喂 `0x3f15b0 ObstacleManager::is_obstacle`。**任一命中 ⇒ 整轮重试**
///    （`0x465e94/0x465ea5/0x465eb6 jne 0x465ee0` → `0x465ee0 mov bpl,1`）。
///
/// 全部通过 ⇒ `0x465f85 set_position(id, (x, y, 0.5))`（第三位 `0x465f6d movabs
/// 0x3fe0000000000000` = **0.5**，是立即数不是 `.rodata` 槽），返回 `false`。
///
/// 0x465a88 与 0x465a9e 分别按容器弱句柄取队伍和坐标管理器。
/// 调用点 0x466fdc 用 rdi 传 self，0x466fd9 用 esi 传实体 id。
/// 额外的随机字输入对应每次尝试中 0x465b33 和 0x465b8a 的两次调用。
```

### `L298–L299` — `impl GraphwarLevelGenerator > fn place_entity(&self, id: u32, next: &mut dyn FnMut() -> u64) -> bool`

```rust
// 0x465ae1 call get_team → 0x465ae9 cmp al,2 / 0x465aeb je 0x465f8e
// （2 = `Option<GraphwarTeam>` 的 None niche，见 graphwar_team_manager::MISSING_TEAM_BYTE）
```

### `L303` — inline: `let mut tries: u32 = 0;`

```rust
// 0x465af1 xor eax,eax
```

### `L305` — `impl GraphwarLevelGenerator > fn place_entity(&self, id: u32, next: &mut dyn FnMut() -> u64) -> bool`

```rust
// 0x465b10 cmp eax,0x64 / 0x465b13 je 0x465f05（100 轮上限）
```

### `L307` — inline: `return true;`

```rust
// 0x465f2b mov bl,1
```

### `L309` — inline: `tries += 1;`

```rust
// 0x465b0e inc eax
```

### `L311` — inline: `let mut x = place_entity_x_abs(next);`

```rust
// 0x465b4b..0x465b67
```

### `L312` — inline: `let y = place_entity_y(next);`

```rust
// 0x465ba2..0x465bc2
```

### `L314` — inline: `x = -x;`

```rust
// 0x465bd3 test r13b,r13b / 0x465bde xorpd 符号位
```

### `L317` — `impl GraphwarLevelGenerator > fn place_entity(&self, id: u32, next: &mut dyn FnMut() -> u64) -> bool`

```rust
// ---- 筛选 1：不贴别的实体（0x465bec..0x465d42）
```

### `L322` — inline: `continue;`

```rust
// 0x465d03..0x465d42 → 0x465b0e
```

### `L325` — `impl GraphwarLevelGenerator > fn place_entity(&self, id: u32, next: &mut dyn FnMut() -> u64) -> bool`

```rust
// ---- 筛选 2：不压障碍（0x465da6..0x465ef5）
```

### `L331` — inline: `continue;`

```rust
// 0x465ee0 mov bpl,1 → 0x465b00 jne→0x465b0e
```

### `L334` — `impl GraphwarLevelGenerator > fn place_entity(&self, id: u32, next: &mut dyn FnMut() -> u64) -> bool`

```rust
// ---- 落点：0x465f85 call set_position(id, [x, y, 0.5])
```

### `L336` — inline: `return false;`

```rust
// 0x465fb1 xor ebx,ebx
```

### `L341–L343`

```rust
// ---------------------------------------------------------------------------
// `place_entity`（`0x465a70`）的常量与两重筛选
// ---------------------------------------------------------------------------
```

### `L345–L349` — const TWO_M53: f64 = f64::from_bits(0x3ca0_0000_0000_0000)

```rust
/// `2^-53`（`[0x19f578]` = `0x3ca0000000000000`）。`(next_u64 >> 11) as f64 * TWO_M53` 是
/// `rand` 的 `StandardUniform<f64>`，值域 `[0, 1)`。
///
/// 写成 `2^-53` 的十进制字面量会被舍到同一个 double，但这里是**位型**断言（`to_bits`），
/// 所以直接写 `f64::from_bits(0x3ca0_0000_0000_0000)` 更硬。
```

### `L352–L355` — const PLACE_ENTITY_RADIUS: f64 = 0.5

```rust
/// 落点半径：`set_position(id, (x, y, 0.5))` 的第三位。
///
/// `0x465f6d movabs rax, 0x3fe0000000000000` —— **立即数编码**，不是 `.rodata` 槽
/// （与 `0x19f6d0` 的 `0.5` 值相同但来源不同，别混）。
```

### `L358` — const PLACE_ENTITY_MAX_TRIES: u32 = 100

```rust
/// 最多尝试次数 = **100**（`0x465b10 cmp eax,0x64`，`0x465b13 je` 到"放弃"出口）。
```

### `L361` — const PLACE_ENTITY_GAP_HALF: f64 = 0.5

```rust
/// "不贴别的实体"的判据里那个附加余量：**`0.5`**（`[0x19f6d0]` = `0x3fe0000000000000`）。
```

### `L364–L367` — const PLACE_ENTITY_GAP_BIG: f64 = 2.0

```rust
/// 同上的第二个附加余量：**`2.0`**（`[0x19f190]` = `0x4000000000000000`）。
///
/// 指令是**两次** `addsd`（`0x465ce9` 加 `0.5`、`0x465cf1` 加 `2.0`），
/// 所以判据是 `p.radius + 0.5 + 2.0`，**不是** `p.radius + 2.5`（后者对超大半径可能差 1 ulp）。
```

### `L370–L373` — const PLACE_ENTITY_ANGLE_STEP: f64 = 0.0625

```rust
/// 16 个探针角度的步长：`ang = (i as f64) * π * 0.0625`，`i = 0,2,…,30`。
///
/// `[0x19fdc8]` 低 8 字节 = `0x400921fb54442d18` = **π**；`[0x19fb60]` = `0x3fb0000000000000` = **0.0625**。
/// 两个 `mulsd`（`0x465e08` / `0x465e10`）⇒ 先乘 π 再乘 0.0625，**不是** `i * (π/16)`。
```

### `L376–L377` — const PLACE_ENTITY_ANGLE_LIMIT: i32 = 32

```rust
/// 角度循环上界：`i` 每次 `+2`（`0x465eb8 add r15d,2`），到 **32** 停（`0x465ebc cmp r15d,0x20`）
/// ⇒ 共 **16** 个角度。
```

### `L380–L391` — fn position_too_close(positions: &GraphwarPlanePosManager, x: f64, y: f64) -> bool

```rust
/// "不贴别的实体"这一步（`0x465c32..0x465d42`）：`true` = 太近，**整轮重试**。
///
/// 逐指令：
/// * `0x465c32 call GraphwarPlanePosManager::get_all_positions` → 键的 `Vec<u32>`；
/// * 逐个 `0x465ca4 call GraphwarPlanePosManager::get_position`；`None`（`0x465ca9 cmp
///   dword [rsp+0x20],1` / `0x465cae jne`）就跳过**这一条**（不是重试）；
/// * `0x465ccb/0x465cd1 subsd` → `dx = p.x - x`、`dy = p.y - y`；
/// * `0x465cda call *slot 0x9baca8 → 0x887090` → [`entity_distance`]；
/// * `0x465ce9 addsd 0.5` / `0x465cf1 addsd 2.0` ⇒ 阈值 `p.radius + 0.5 + 2.0`；
/// * `0x465cf9 ucomisd xmm1,xmm0` + `0x465cfd jbe`：`阈值 <= 距离`（够远）才**继续看下一个**；
///   `<` 就 `0x465d03` 起释放并 `0x465d42 jmp 0x465b0e`（重试）。
/// * 遍历完（`0x465c69 cmp r13,rbp` / `0x465c6c je`）都没触发 ⇒ 这一步通过。
```

### `L403–L414` — fn placement_blocked(mut occupied: impl FnMut([f64; 2]) -> bool, x: f64, y: f64) -> bool

```rust
/// "不压障碍"这一步（`0x465da6..0x465ef5`）：`true` = 被挡，**整轮重试**。
///
/// 逐指令：
/// * `0x465dd3..0x465de6` 把 `(x, y)` 拼成一个 `(f64,f64)` 基数（`unpcklpd`）；
/// * `0x465e03 cvtsi2sd` / `0x465e08 mulsd π` / `0x465e10 mulsd 0.0625` → 角度；
/// * `0x465e28 call *slot 0x9bbed0`（`sincos`）→ `sin` 写 `[rsp+0xb8]`、`cos` 写 `[rsp+0xb0]`，
///   随后 `0x465e2e/0x465e37` 拼成 `(cos, sin)`；
/// * 0x465e8d / 0x465e9e / 0x465eaf 对应的三个探针按 **0.25 → 0.5 → 1.0** 的顺序依次调 `0x3f15b0 GraphwarObstacleManager::is_obstacle`
///   （`||` 短路：`0x465e92 test al,al / jne` 命中就跳走，后两个不再调）；
/// * `0x465eb8 add r15d,2` / `0x465ebc cmp r15d,0x20` / `0x465ec0 jne` ⇒ 16 个角度全过 ⇒ `bpl=0`（不被挡）。
///
/// ⚠️ 探针**只测 3 个点、不测基点本身**：基点上有没有障碍不影响判定（这是原版行为，不是缺陷）。
```

### `L416` — inline: `let mut i: i32 = 0;`

```rust
// 0x465df7 xor r15d,r15d
```

### `L418` — `fn placement_blocked(mut occupied: impl FnMut([f64; 2]) -> bool, x: f64, y: f64) -> bool`

```rust
// 0x465e03..0x465e10
```

### `L420` — `fn placement_blocked(mut occupied: impl FnMut([f64; 2]) -> bool, x: f64, y: f64) -> bool`

```rust
// Linux 0x465e28 调 glibc，Windows 0xd67e1 调 PE 0x13753d0。
```

### `L422` — `fn placement_blocked(mut occupied: impl FnMut([f64; 2]) -> bool, x: f64, y: f64) -> bool`

```rust
// 0x465e78 addpd（一倍）/ 0x465e5d addpd（半倍）/ 0x465e65 addpd（四分之一倍）
```

### `L426` — inline: `return true;`

```rust
// 0x465ee0 mov bpl,1
```

### `L429` — inline: `i += 2;`

```rust
// 0x465eb8
```

### `L431` — inline: `false`

```rust
// 0x465ec6 xor ebp,ebp
```

### `L434–L436`

```rust
// ---------------------------------------------------------------------------
// `place_entity` 的四个算术子段（单独拆出来是为了**能单独对拍**）
// ---------------------------------------------------------------------------
```

### `L438–L447` — fn place_entity_x_abs(next: &mut dyn FnMut() -> u64) -> f64

```rust
/// `place_entity` 里 `|x|` 的来源：`t * 23.0 + 1.0`，`t = (next_u64 >> 11) as f64 * 2^-53`。
///
/// 三条常数逐位（`观测`，`.rodata` 直接读 8 字节）：
/// * `[0x19f578]` = `0x3ca0000000000000` = **2^-53**（`1.1102230246251565e-16`）；
/// * `[0x19f120]` = `0x4037000000000000` = **23.0**；
/// * `[0x19f570]` = `0x3ff0000000000000` = **1.0**。
///
/// ⇒ 返回值 ∈ **`[1.0, 24.0)`**。指令序（`0x465b4b shr r14,0xb` / `0x465b57 mulsd` /
/// `0x465b5f mulsd` / `0x465b67 addsd`）是 `先乘 2^-53 再乘 23 再加 1`，
/// **不是** `t*(23.0) + 1.0` 的另一种结合方式 —— 顺序不同会有 1 ulp 差，所以按指令序写。
```

### `L453–L454` — fn place_entity_y(next: &mut dyn FnMut() -> u64) -> f64

```rust
/// `0x465bb6..0x465bc2` 顺次做自加、乘 14.0、加 -14.0。结果位于 [-14, 14)。
/// 槽 `0x19f7f0` / `0x19fbe8` 的二进制值只有符号位不同。
```

### `L460–L466` — fn entity_distance(dx: f64, dy: f64) -> f64

```rust
/// `place_entity` 的"不贴别的实体"判据里的距离：**朴素 `sqrt(dx² + dy²)`**。
///
/// 真身是 `slot 0x9baca8 → 0x887090`，**整条函数只有 6 条指令**：
/// `mulsd xmm0,xmm0` / `mulsd xmm1,xmm1` / `addsd xmm1,xmm0` / `xorps xmm0,xmm0` /
/// `sqrtsd xmm0,xmm1` / `ret`（`addr_probe.py dis 0x887090`）。
/// ⇒ **不是** libm `hypot`（`hypot` 有溢出/次正规保护，两者在大值上会给出不同位型；
/// `docs/06` §? 已用 1e200 处 5 例位型不同证伪过一次"这是 hypot"的猜测）。
```

### `L468` — `fn entity_distance(dx: f64, dy: f64) -> f64`

```rust
// 0x887090：dx²、dy²、相加、sqrtsd
```

### `L472–L477` — fn probe_offset(cos: f64, sin: f64, k: f64) -> (f64, f64)

```rust
/// `place_entity` 的"不压障碍"判据：`base + k * (cos, sin)`，`k ∈ {1.0, 0.5, 0.25}`。
///
/// 指令序（`0x465e4c mulpd` 用 `[0x19ca70]` 的 16 字节 = `(0.5, 0.5)`）：
/// 先 `0.5*(cos,sin)` 得半倍，**再乘一次 0.5** 得四分之一倍，最后 `addpd` 上基数。
/// 所以 `k = 0.25` 那条实际是 `(0.5*cos)*0.5`（二次乘 2 的幂，逐位等于 `0.25*cos`，
/// 但按指令序写才能保证将来的改动不会悄悄换成 `0.25*`）。
```

### `L490–L492`

```rust
// ---------------------------------------------------------------------------
// 关卡 → 障碍参数（21 关全表）与"种子 → 障碍"的入口
// ---------------------------------------------------------------------------
```

### `L494` — enum ObstacleMode

```rust
/// 21 关使用的三种障碍模式，见 docs/11-levelgen.md。
```

### `L497` — `enum ObstacleMode`

```rust
/// 整关没有障碍（`level_0`/`level_1`/`level_16`）。
```

### `L499` — `enum ObstacleMode`

```rust
/// 中心单障碍：1 颗、位置恒 `(0,0)`、`r = u*5+3 ∈ [3,8)`（[`generate_center`]）。
```

### `L501` — `enum ObstacleMode`

```rust
/// 随机散布：`n = trunc(normal()*7+15)`、钳到下界 `min_count`（[`generate`]）。
```

### `L505` — struct ObstacleParams

```rust
/// 一关的障碍参数：模式 + 散布式的个数**下界** `min_count`。
```

### `L509–L510` — `struct ObstacleParams`

```rust
/// 散布式 `n` 的下界（`docs/118` §7.2：`if n <= min_count { n = min_count }`）。
/// 非散布式一律 0；中心式的"数量 1"由 [`generate_center`] 自身保证。
```

### `L514–L529` — const LEVEL_OBSTACLE_PARAMS: [ObstacleParams; 21] = [

```rust
/// **21 关的障碍参数表**（0 基：`LEVEL_OBSTACLE_PARAMS[0]` = `level_0` = 第 1 关）。
///
/// 逐条抄自 `docs/118` §7.1 的「障碍（模式 / 数量）」列。该列每个格子都带证据短码：
/// `C` = `.data.rel.ro` 里的**闭包预设记录**（地址可指认，写在下面每行的注释里），
/// `R` = 385 份 replay 的**运行时真值**。两列 21/21 一致，所以这张表的证据等级是
/// **逐位验证 + 运行时**（本仓库 `AGENTS.md` 的四档里最高的一档）。
///
/// 同一张表在客户端 `client/src/app/campaign.gd` 里也有一份（`obstacles`/`obstacle_min`
/// 字段，界面用）；两处必须一致 —— `_scaffold/api.rs` 的单测
/// `level_params_match_docs_118_table` 把这张表与文档原文钉在一起。
///
/// ⚠️ 注意事项：
/// 1. `min_count` 是**下界不是定值**（`docs/118` §7.2 有运行时硬证据：关 11/18/20
///    出现过恰好 10 个、关 5/21 出现过恰好 15 个）；
/// 2. 表里的"数量"对散布式**不是**实际个数 —— 实际个数每局都不同，
///    这正是本表的第 3 列（模式）配上第 4 列（下界）而不是"固定坐标表"的原因。
```

### `L531`

```rust
// 关 1  Level 0   无障碍      〔C 0x95a350 / 0x95a378；R 0 个〕
```

### `L533`

```rust
// 关 2  Level 1   无障碍      〔C；R 0〕
```

### `L535`

```rust
// 关 3  Level 2   中心单障碍  〔C 0x49f1c0；R 1 个 @(0,0) r=3.34〕
```

### `L537`

```rust
// 关 4  Level 3   中心单障碍  〔C 0x49f370；R 1 个 @(0,0) r=4.81/6.75〕
```

### `L539`

```rust
// 关 5  Level 4   散布 min=15 〔C 0x49fe80；R 15 个〕
```

### `L541`

```rust
// 关 6  Level 5   散布 min=5  〔C 0x4a12f0；R 17 个〕
```

### `L543`

```rust
// 关 7  Level 6   散布 min=10 〔C 0x4a2410；R 17 个〕
```

### `L545`

```rust
// 关 8  Level 7   散布 min=6  〔C 0x4a2da0；R 16 个〕
```

### `L547`

```rust
// 关 9  Level 8   散布 min=10 〔C 0x4a2410；R 16 个〕
```

### `L549`

```rust
// 关 10 Level 9   散布 min=5  〔C 0x4a12f0；R 15/17 个〕
```

### `L551`

```rust
// 关 11 Level 10  散布 min=10 〔C 0x4a2410；R 10/13 个〕
```

### `L553`

```rust
// 关 12 Level 11  散布 min=5  〔C 0x4a12f0；R 15 个〕
```

### `L555`

```rust
// 关 13 Level 12  中心单障碍  〔C 0x4a5e80；R 1 个 @(0,0) r=5.69〕
```

### `L557`

```rust
// 关 14 Level 13  散布 min=10 〔C 0x4a2410；R 12/27 个〕
```

### `L559`

```rust
// 关 15 Level 14  散布 min=5  〔C 0x4a12f0；R 21 个〕
```

### `L561`

```rust
// 关 16 Level 15  散布 min=10 〔C 0x4a2410；R 10…29 个〕
```

### `L563`

```rust
// 关 17 Level 16  无障碍      〔C 0x95d358；R 0〕
```

### `L565`

```rust
// 关 18 Level 17  散布 min=10 〔C 0x4a2410；R 10 个〕
```

### `L567`

```rust
// 关 19 Level 18  散布 min=10 〔C 0x4a2410；R 14/15/23/29 个〕
```

### `L569`

```rust
// 关 20 Level 19  散布 min=10 〔C 0x4a2410；R 10…25 个〕
```

### `L571`

```rust
// 关 21 Level 20  散布 min=15 〔C 0x49fe80；R 15…31 个〕
```

### `L575` — const LEVEL_COUNT: usize = LEVEL_OBSTACLE_PARAMS.len()

```rust
/// 关卡总数（= 表长）。`docs/118` §5.2 有三处独立证据。
```

### `L578–L585` — fn seed_key(seed: u64) -> [u8; 32]

```rust
/// 种子 → ChaCha 的 32 字节 key（**我们自定的展开**，不是原版的做法）。
///
/// 原版是在开局时从 `/dev/urandom` 取 key（`docs/57` `seed-source`），所以**没有**
/// "种子 → key"这层映射可抄；这里用 splitmix64 把 64 位种子摊成 4 个 64 位字，
/// 目的只是"同种子必然同结果、不同种子必然不同结果"，并避开 `seed=0` 得到全零 key。
///
/// 证据等级：**自定**（`docs/126` §2.3 写清了这一点：本函数生成的障碍与任何一份
/// 原版抓包都**不会**逐位相同；能对上的是**公式与分布**，不是具体数值）。
```

### `L590` — `fn seed_key(seed: u64) -> [u8; 32]`

```rust
// splitmix64（与 `rand` 的 `SeedableRng::seed_from_u64` 同一构造，常量照抄）
```

### `L601` — fn params_for_level(level_index: usize) -> Option<ObstacleParams>

```rust
/// 该关的障碍参数；关卡号越界返回 `None`。
```

### `L606–L623` — fn obstacles_from_seed(level_index: usize, seed: u64) -> Option<Vec<Obstacle>>

```rust
/// **按（关卡, 种子）生成一关的障碍** —— `GW2Rebuild.level_obstacles` 的语义本体。
///
/// 走的是本文件既有、已被逐位验证的两个生成器（[`generate`] 13/13 逐位、
/// [`generate_center`]），**不重写公式**。
///
/// # 种子语义（重要，见 `docs/126` §2.2）
///
/// 原版每局的障碍布局**逐局不同**（`docs/118` §7.1 的 `R` 列：关 16 出现过 10…29 个），
/// 因为种子是每局开局从 `/dev/urandom` 抽的（`docs/57`）。所以"种子"是**调用方的输入**：
///
/// * 同一个 `(level_index, seed)` 必然得到**逐位相同**的障碍（可复现、可写测试）；
/// * 换 `seed` 就换一局布局（等价于原版"再开一局"）；
/// * 原版的随机流（ChaCha 的 key/counter）我们没有，所以**给定种子也无法**复现某一份
///   历史抓包的布局 —— 见 [`seed_key`] 的证据等级说明。
///
/// 另外：`docs/56` §2 观测到原版的关卡生成**从随机流第 3 个 `next_u64` 开始**
/// （前 3 个被别处消费）。我们的种子语义是"从流的第 0 个开始"，因为这个流本来就不是
/// 原版那条 —— 若将来拿到原版的 key，需要先丢弃 3 个 `next_u64` 再调本函数。
```

### `L631` — `fn obstacles_from_seed(level_index: usize, seed: u64) -> Option<Vec<Obstacle>>`

```rust
// 离线查询只收集散布结果，运行时由 generate_terrain 直接写入管理器。
```

### `L736` — `mod generation_flow_tests > fn rejected_connectivity_repositions_without_regenerating_terrain()`

```rust
// 原版同一地形内不清失败布局的缓冲。
```

### `L823–L824` — `mod generation_flow_tests > fn default_generation_runs_both_callbacks()`

```rust
// 0x474807..0x47486a。地形返回后释放按值传入的 Weak，
// 验收闭包借用的那一份要保留到生成器返回。
```

### `L891` — `mod generation_flow_tests > fn equal_team_balance_allows_one_percent_of_the_larger_count()`

```rust
// 两队队内有向可达对数为 99 / 100：abs=1 <= max/100=1。
```

### `L902–L908` — const REAL_RADIUS: (f64, f64, f64, usize) = (0.8, 5.156226615041793, 2.508600, 3)
- Scope: `mod tests`

```rust
// ===================================================================
// T59 真值（**真实抓包**）—— `fixtures/levelgen_draws.txt`（120 个真实 ChaCha 值，
// sha256 ca2620cb…）+ `fixtures/levelgen_obstacles.txt`（同一局真实发布的 13 个
// `AddObstacle`，sha256 5356a931…）。复算：`tools/gen_test_expectations2.py` 的 `V/*` 段。
// ===================================================================
/// 真实障碍的统计（13 个）：半径 min **0.8**（真值里有 **3 个**正好是 0.8 ⇒ 半径下限夹紧）、
/// max 5.156227、均值 2.5086；x ∈ [-30.571033, 13.583360]、y ∈ [-17.606614, 17.887018]。
```

### `L910` — const REAL_DRAWS_HEAD: [u64; 4] = [
- Scope: `mod tests`

```rust
/// 真实随机流的前 4 个值（`levelgen_draws.txt` 头四行）。
```

### `L917` — const REAL_OBSTACLE_COUNT: usize = 13
- Scope: `mod tests`

```rust
/// 一次真实运行发布的障碍个数（散布式）。
```

### `L919` — const REAL_OBSTACLE_BITS_SHA256: &str =
- Scope: `mod tests`

```rust
/// 13 个障碍 × (x,y,r) 的 IEEE754 位型串 sha256（测试里逐值比，这里登记指纹）。
```

### `L948` — fn terrain_events(next: &mut dyn FnMut() -> u64, min_count: i32) -> Vec<Obstacle>
- Scope: `mod tests`

```rust
/// 真实随机流 → 真实障碍，必须逐位一致（T59 已补 sha256 出处与统计真值）。
```

### `L972` — `mod tests > fn replays_captured_level_exactly()`

```rust
// T59 真值：夹具指纹与前四个随机值（真抓包原文）
```

### `L977` — inline: `let mut i = 3usize;`

```rust
// 关卡生成从第 3 个随机数开始（docs/56）
```

### `L993–L1002` — fn generate_terrain_takes_min_count_as_the_floor_and_keeps_the_stream_prefix()
- Scope: `mod tests`

```rust
/// `generate_terrain`（`0x466c40`）：**入参是 `min_count`（下限），其余与散布循环同一条随机流**。
///
/// 期望值来源（全部来自反汇编，`docs/06-verification.md` (6-161.4)）：
/// * `mulsd 7.0` + `addsd 15.0` ⇒ 个数 = `trunc(normal()*7+15)`；
/// * `cmp r12d, ebp / cmovle r12d, ebp` ⇒ **n = max(n, 入参)**（signed），
///   所以 `min_count` 只会把条数**抬高**，不会改动前 n 个障碍的取值；
/// * 被调者先 `call 0x3f19a0`（clear）再散布 ⇒ 这里以 `generate` 表达后半段。
///
/// 用**真抓包随机流**（`draws()`，T59 夹具）当输入 ⇒ 这是"原版入口 + 真实输入"的复现，
/// 不是自洽断言：`min_count = 0` 时必须逐位复现真实发布的 13 个障碍。
```

### `L1006` — `mod tests > fn generate_terrain_takes_min_count_as_the_floor_and_keeps_the_stream_prefix()`

```rust
// ① min_count = 0 ⇒ 与真实抓包逐位相同（13 个障碍）
```

### `L1007` — inline: `let mut i = 3usize;`

```rust
// 关卡生成从第 3 个随机数开始（docs/56）
```

### `L1021–L1022` — `mod tests > fn generate_terrain_takes_min_count_as_the_floor_and_keeps_the_stream_prefix()`

```rust
// ② min_count = 15（`setup_level_4..7` 的立即数 `mov w1,#0xf`）⇒ 条数被抬到 15，
//    而**前 13 个与 ① 逐个逐位相同**（同一个流、同一个循环，只是多跑两轮）
```

### `L1038` — `mod tests > fn generate_terrain_takes_min_count_as_the_floor_and_keeps_the_stream_prefix()`

```rust
// ③ 反面对照：min_count 高到超过随机流能产出的条数时，条数就是 min_count
```

### `L1041` — inline: `let v = d[i.min(d.len() - 1)];`

```rust
// 流不够就重复最后一个（只为把条数顶起来）
```

### `L1049–L1051` — fn normal_is_reasonably_distributed()
- Scope: `mod tests`

```rust
/// T59 真值：不再只查"我方 normal() 的均值/方差"，而是查**真抓包那 13 个障碍**的统计 ——
/// 半径 min 0.8（3 个正好卡在下限）、max 5.156、均值 2.5086，且我方 `generate(真实随机流)`
/// 必须复现同一组半径（逐位）。
```

### `L1072` — `mod tests > fn normal_is_reasonably_distributed()`

```rust
// ---- T59 真值：真实发布的那 13 个障碍的半径统计 ----
```

### `L1090` — `mod tests > fn normal_is_reasonably_distributed()`

```rust
// 逐位：我方生成器的半径必须与真实发布的一致
```

### `L1096–L1098` — fn center_mode_is_one_obstacle_at_origin()
- Scope: `mod tests`

```rust
/// T59：**换不了**（如实登记）。真实抓包那一局是散布式（13 个障碍），**没有**中心模式的
/// 真实样本；而"中心模式整关 1 个障碍"是 `LEVEL_OBSTACLE_PARAMS`+`generate_center` 的我方语义。
/// 这一条保留为契约/回归断言，不当成复原证据。
```

### `L1113–L1115` — `mod tests`

```rust
// -----------------------------------------------------------------
// 21 关参数表 + "种子 → 障碍"入口（`docs/126`）
// -----------------------------------------------------------------
```

### `L1117–L1121` — fn level_params_match_docs_118_table()
- Scope: `mod tests`

```rust
/// 表必须与 `docs/118` §7.1 **逐条**一致。
///
/// 这里的期望值是**照文档原文重抄一遍**（关号 / 模式 / `min_count`），不是
/// `LEVEL_OBSTACLE_PARAMS` 的镜像：表被改错时这条测试才会红。
/// 短码 `N/C/S` = None / Center / Scatter（文档写的是「无障碍 / 中心单障碍 / 散布式」）。
```

### `L1125` — inline: `('N', 0),`

```rust
// 关 1  Level 0   无障碍
```

### `L1126` — inline: `('N', 0),`

```rust
// 关 2  Level 1   无障碍
```

### `L1127` — inline: `('C', 0),`

```rust
// 关 3  Level 2   中心单障碍（r∈[3,8)）
```

### `L1128` — inline: `('C', 0),`

```rust
// 关 4  Level 3   中心单障碍
```

### `L1129` — inline: `('S', 15),`

```rust
// 关 5  Level 4   散布式 min_count = 15
```

### `L1130` — inline: `('S', 5),`

```rust
// 关 6  Level 5   散布式 min_count = 5
```

### `L1131` — inline: `('S', 10),`

```rust
// 关 7  Level 6   散布式 min_count = 10
```

### `L1132` — inline: `('S', 6),`

```rust
// 关 8  Level 7   散布式 min_count = 6
```

### `L1133` — inline: `('S', 10),`

```rust
// 关 9  Level 8   散布式 min_count = 10
```

### `L1134` — inline: `('S', 5),`

```rust
// 关 10 Level 9   散布式 min_count = 5
```

### `L1135` — inline: `('S', 10),`

```rust
// 关 11 Level 10  散布式 min_count = 10
```

### `L1136` — inline: `('S', 5),`

```rust
// 关 12 Level 11  散布式 min_count = 5
```

### `L1137` — inline: `('C', 0),`

```rust
// 关 13 Level 12  中心单障碍
```

### `L1138` — inline: `('S', 10),`

```rust
// 关 14 Level 13  散布式 min_count = 10
```

### `L1139` — inline: `('S', 5),`

```rust
// 关 15 Level 14  散布式 min_count = 5
```

### `L1140` — inline: `('S', 10),`

```rust
// 关 16 Level 15  散布式 min_count = 10
```

### `L1141` — inline: `('N', 0),`

```rust
// 关 17 Level 16  无障碍
```

### `L1142` — inline: `('S', 10),`

```rust
// 关 18 Level 17  散布式 min_count = 10
```

### `L1143` — inline: `('S', 10),`

```rust
// 关 19 Level 18  散布式 min_count = 10
```

### `L1144` — inline: `('S', 10),`

```rust
// 关 20 Level 19  散布式 min_count = 10
```

### `L1145` — inline: `('S', 15),`

```rust
// 关 21 Level 20  散布式 min_count = 15
```

### `L1165` — fn every_level_generates_through_the_seeded_entry()
- Scope: `mod tests`

```rust
/// 21 关**全都**生成得出来（无障碍的关返回空表而不是错误）。
```

### `L1183` — `mod tests > fn every_level_generates_through_the_seeded_entry()`

```rust
// 公式自带的界：x = (2r+25)(2u−1) ⇒ |x| ≤ 2r+25（docs/55 §2）
```

### `L1191` — fn seeded_generation_is_reproducible_and_seed_dependent()
- Scope: `mod tests`

```rust
/// 同种子逐位可复现；换种子换布局。
```

### `L1194` — `mod tests > fn seeded_generation_is_reproducible_and_seed_dependent()`

```rust
// 关 21（Level 20，散布 min=15）障碍最多，最能看出差别
```

### `L1210–L1211` — fn seeded_entry_reuses_the_verified_generators()
- Scope: `mod tests`

```rust
/// 反"偷偷重写生成器"：入口必须与既有 `generate` / `generate_center` 在**同一条流**上
/// 逐位一致（`generate` 的 13/13 逐位验证才是真值来源，见 `docs/61`）。
```

### `L1237` — fn out_of_range_level_has_no_params()
- Scope: `mod tests`

```rust
/// 关卡号越界 → `None`（由 `_scaffold/api.rs` 翻成 `ok:false`）。
```

### `L1245` — fn degenerate_seeds_are_safe()
- Scope: `mod tests`

```rust
/// 退化种子（0 / 全 1 / 高位全满）不 panic、不产生非有限值。
```

### `L1258–L1259` — fn scatter_counts_vary_with_the_seed()
- Scope: `mod tests`

```rust
/// 散布式的个数**不是**常数：同关卡换 8 个种子应当出现不止一种个数
/// （`docs/118` §7.1 的 `R` 列观测到同一关 10…29 个）。
```

### `L1263` — inline: `.map(|s| obstacles_from_seed(15, 1000 + s).unwrap().len())`

```rust
// 关 16 Level 15
```

### `L1271–L1277` — mod place_entity_tests

```rust
// ===========================================================================
// `place_entity`（`0x465a70`）的验收
//
// 期望值**全部来自反汇编**：`.rodata` 槽的 8 字节位型（`dumpconst.py` 直接读 `.so`）、
// 立即数编码、以及"哪个分支走哪条出口"。**没有一条**来自本实现的输出。
// 随机源按 0x47f700 的返回序列重放。
// ===========================================================================
```

### `L1285` — struct Draws
- Scope: `mod place_entity_tests`

```rust
/// 固定 draw 序列 + 调用计数（计数用来证明"一次随机数都没取"这类结论）。
```

### `L1296` — fn next(&mut self) -> u64
- Scope: `mod place_entity_tests > impl Draws`

```rust
/// 序列用完就一直重复最后一个（模拟"每轮取两个"的无限流）。
```

### `L1324–L1326` — const DRAW_HALF: u64 = 1 << 63
- Scope: `mod place_entity_tests`

```rust
/// `t = 0.5` 的那个 draw：`(x >> 11) as f64 * 2^-53 == 0.5` ⇔ `x = 2^52 << 11 = 2^63`。
///
/// 由 `0x465b4b shr r14,0xb` + `0x465b57 mulsd 2^-53` 两条指令推出，不是试出来的。
```

### `L1329–L1330` — const X_ABS_HALF: f64 = 12.5
- Scope: `mod place_entity_tests`

```rust
/// 上面那个 draw 代入两条公式后的**手算值**（常数见 [`TWO_M53`] 等）：
/// `|x| = 0.5 * 23 + 1 = 12.5`；`y = (0.5+0.5) * 14 + (-14.0) = 0.0`。
```

### `L1334–L1336` — fn constants_match_the_binary_bit_for_bit()
- Scope: `mod place_entity_tests`

```rust
// ------------------------------------------------------------------
// 1. 常数位型（`.rodata` / 立即数，逐位）
// ------------------------------------------------------------------
```

### `L1339` — `mod place_entity_tests > fn constants_match_the_binary_bit_for_bit()`

```rust
// [0x19f578] = 0x3ca0000000000000 = 2^-53
```

### `L1341` — `mod place_entity_tests > fn constants_match_the_binary_bit_for_bit()`

```rust
// 0x465f6d movabs 0x3fe0000000000000
```

### `L1343` — `mod place_entity_tests > fn constants_match_the_binary_bit_for_bit()`

```rust
// [0x19f6d0] = 0x3fe0000000000000
```

### `L1345` — `mod place_entity_tests > fn constants_match_the_binary_bit_for_bit()`

```rust
// [0x19f190] = 0x4000000000000000
```

### `L1347` — `mod place_entity_tests > fn constants_match_the_binary_bit_for_bit()`

```rust
// [0x19fb60] = 0x3fb0000000000000
```

### `L1349` — `mod place_entity_tests > fn constants_match_the_binary_bit_for_bit()`

```rust
// 0x465b10 cmp eax,0x64 / 0x465ebc cmp r15d,0x20
```

### `L1352` — `mod place_entity_tests > fn constants_match_the_binary_bit_for_bit()`

```rust
// [0x19fdc8] 低 8 字节 = 0x400921fb54442d18（π）；`f64::consts::PI` 必须是同一个位型
```

### `L1356–L1358` — fn x_abs_is_one_plus_t_times_23()
- Scope: `mod place_entity_tests`

```rust
// ------------------------------------------------------------------
// 2. 两个坐标公式的端点（手算，来自常数）
// ------------------------------------------------------------------
```

### `L1361` — `mod place_entity_tests > fn x_abs_is_one_plus_t_times_23()`

```rust
// t = 0 ⇒ 0*23 + 1 = 1.0（下界）
```

### `L1363` — `mod place_entity_tests > fn x_abs_is_one_plus_t_times_23()`

```rust
// t = 0.5 ⇒ 12.5
```

### `L1365` — `mod place_entity_tests > fn x_abs_is_one_plus_t_times_23()`

```rust
// t = (2^53-1)*2^-53 = 1 - 2^-53 ⇒ 23*(1-2^-53)+1（上确界，取不到 24.0）
```

### `L1375` — `mod place_entity_tests > fn y_is_centered_on_zero()`

```rust
// t = 0 ⇒ (0+0)*14 + (-14.0) = -14.0（下界，**负号**来自 0xc02c000000000000）
```

### `L1378` — `mod place_entity_tests > fn y_is_centered_on_zero()`

```rust
// t → 1 ⇒ 28 - 14.0 = 14.0（上确界）
```

### `L1385–L1387` — fn entity_distance_is_the_naive_square_root()
- Scope: `mod place_entity_tests`

```rust
// ------------------------------------------------------------------
// 3. 距离 / 探针缩放（`0x887090` / `0x465e4c..0x465e78`）
// ------------------------------------------------------------------
```

### `L1390` — `mod place_entity_tests > fn entity_distance_is_the_naive_square_root()`

```rust
// 3-4-5
```

### `L1393–L1394` — `mod place_entity_tests > fn entity_distance_is_the_naive_square_root()`

```rust
// 大值上**不**做 hypot 的溢出保护：1e200 平方溢出成 inf ⇒ sqrt(inf) = inf。
// libm `hypot(1e200,1e200)` 会给 ≈1.414e200，两者不同 ⇒ 这条同时是"不是 hypot"的负对照。
```

### `L1407–L1409` — fn missing_team_returns_false_and_draws_nothing()
- Scope: `mod place_entity_tests`

```rust
// ------------------------------------------------------------------
// 4. 三条出口
// ------------------------------------------------------------------
```

### `L1412` — `mod place_entity_tests > fn missing_team_returns_false_and_draws_nothing()`

```rust
// 0x465ae9 cmp al,2 / 0x465aeb je 0x465f8e：队表里没有这个 id ⇒ 直接 false
```

### `L1426` — `mod place_entity_tests > fn team1_gets_negative_x_and_team2_positive()`

```rust
// 0x465bd3 test r13b,r13b / 0x465bde xorpd [0x19e690]（符号位）⇒ 只有 team==Team1(=0) 才取负
```

### `L1446` — `mod place_entity_tests > fn too_close_retries_all_hundred_and_gives_up()`

```rust
// 0x465cf9 ucomisd / 0x465cfd jbe：距离 < radius+0.5+2.0 ⇒ 整轮重试
```

### `L1450` — `mod place_entity_tests > fn too_close_retries_all_hundred_and_gives_up()`

```rust
// 先在落点 (-12.5, 0.0) 附近放一个 radius=0.5 的实体：距离 1.0 < 0.5+0.5+2.0=3.0 ⇒ 太近
```

### `L1454` — inline: `let mut d = Draws::new(&[DRAW_HALF, DRAW_HALF]);`

```rust
// 序列用完会一直重复 ⇒ 每轮都是同一个落点
```

### `L1463` — `mod place_entity_tests > fn far_enough_position_is_accepted()`

```rust
// 同一个落点，但把既有实体挪到距离 4.5 > 3.0 的地方 ⇒ 通过
```

### `L1467` — inline: `pos.borrow().set_position(1, [-8.0, Y_HALF, 0.5].into());`

```rust
// dx = 4.5, dy = 0
```

### `L1479–L1482` — `mod place_entity_tests > fn obstacle_on_a_probe_point_blocks_but_one_outside_the_ring_does_not()`

```rust
// 基点 = (-12.5, 0.0)（Team1 + DRAW_HALF）
// 0x465e03..0x465e10 角度 = i*π*0.0625，i=0 ⇒ (cos,sin)=(1,0)
// ⇒ 三个探针在 (-12.25,0.0) / (-12.0,0.0) / (-11.5,0.0)（k=0.25/0.5/1.0）
// 距离基点最近的**不**探到的位置：|Δ| > 1.0
```

### `L1486` — `mod place_entity_tests > fn obstacle_on_a_probe_point_blocks_but_one_outside_the_ring_does_not()`

```rust
// (a) 障碍压在 k=1.0 那个探针上（Δx=+1.0）⇒ 被挡 ⇒ 100 轮后放弃
```

### `L1496` — `mod place_entity_tests > fn obstacle_on_a_probe_point_blocks_but_one_outside_the_ring_does_not()`

```rust
// (b) 障碍在 Δx=+1.5（超出 1.0 的探针环）⇒ 16 个角度 × 3 个探针都不碰它 ⇒ 通过
```

### `L1537–L1538` — `mod place_entity_tests > fn original_placement_bits_probe_order_and_retries()`

```rust
// PE 0xd63d0 takes the same retries and writes the same PosInfo.
// Only probe coordinates with independent DLL evidence can vary.
```
