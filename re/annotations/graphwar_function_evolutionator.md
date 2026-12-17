# Reverse-Engineering Annotations: `src/graphwar_function_evolutionator.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_function_evolutionator.rs`)
- **Current location**: `src/graphwar_function_evolutionator.rs`
- **Migrated comment lines**: 916 full-line comments (382 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L10`

```rust
//! 随机函数生成器：AI 的初始种群与变异都靠它抽 token。
//!
//! 全部数值直接读自二进制（`docs/71-token-weights.md`）：
//!
//! * 加权抽样用 `random % 85`，按区间映射到 tag；
//! * 常数 token = `N(0,1) × 10.2`（缩放常数在 `.rodata 0x19f758`）；
//! * 权重表见 [`TABLE`]，合计 [`TOTAL_WEIGHT`] = 85。
//!
//! 运行时用 40 万样本核过一遍（`tools/hook_token_tags.js`），
//! 实测频率与下表逐项吻合到小数点后第二位。
```

## Item & Inline Reverse-Engineering Comments

### `L27` — const TOTAL_WEIGHT: u32 = 85

```rust
/// 权重总和，也就是二进制里 `random % 0x55` 的模数。
```

### `L30–L32` — const CONST_SCALE: f64 = 10.2

```rust
/// 常数 token 的标准差：`N(0,1) × 10.2`。
///
/// GW1 的 `RANDOM_FUNC_VALUE_MEAN` 同样是 10.2，两代一致。
```

### `L35` — enum VarMode

```rust
/// 变量模式。**实测**（`docs/71` §5.1）：同一个分派表在两种模式下对"变量槽位"的处理不同。
```

### `L39` — `enum VarMode`

```rust
/// 普通模式 `y = f(x)`：10 个变量权重全部给 `x`。
```

### `L41` — `enum VarMode`

```rust
/// 微分方程模式 `y' = f(x, y)`：拆成 `x` 6 个 + `y` 4 个。
```

### `L45–L49` — const TABLE_NORMAL: &[(Function, u32)] = &[

```rust
/// `(tag, 权重)`，按分派表里的下标顺序排列。
///
/// 注意 `VarX` 的权重是 10 而不是 6：分派表里 11–16 走立即数分支、
/// 17–20 走"栈上预存值"分支，普通模式下两者都产出 `x`。
/// 运行时实测 `x` 占 11.77%（= 10/85），据此确认。
```

### `L68` — const TABLE_DIFFEQ: &[(Function, u32)] = &[

```rust
/// 微分方程模式：分派表 idx 11–16 给 `x`（6 个权重）、idx 17–20 给 `y`（4 个权重）。
```

### `L88` — fn table(mode: VarMode) -> &'static [(Function, u32)]

```rust
/// 取当前模式的权重表。
```

### `L96–L110` — struct Words<'a>

```rust
// ---------------------------------------------------------------------------
// 字流：二进制**按 u32 字**取随机数（`docs/06-verification.md` (6-77)）
// ---------------------------------------------------------------------------
//
// 真二进制的 RNG 状态是一块 **64 个 u32** 的输出块 + 块内游标
// （`0x4ef127 mov 0x110(%rax),%rcx`，`>= 0x40` 就 refill）：
//
// * **每个 tag 抽样只吃 1 个字**：`0x4ef193 mov 0x10(%r13,%rcx,4),%r12d` + `0x4ef198 inc %rcx`；
// * 取 64 位（`next_u64` = `0x502b20`）时游标一次 **+2**、读的是同一块里的 8 个字节
//   （`0x502b49 lea (%rax+2),%rcx` / `0x502b54 mov (%r15,%rax,4),%rbx`）⇒ 低半在前、高半在后。
//
// 我们的对外接口是 `FnMut() -> u64`（一次两个字），所以这里把它**还原成字流**：
// 取一个 u64 后低 32 位先出、高 32 位留着下一次出。
// 这样"1 个字"与"2 个字"的抽样都落在与二进制**完全相同**的字序上（T23 的注入实验可逐 token 对齐）。
// （`docs/06-verification.md` (6-73.4) 的 C3 卡点就是这条：我方此前每抽一个 tag 就吃掉 2 个字。）
```

### `L113` — `struct Words<'a>`

```rust
/// 上一个 u64 里还没被取走的高 32 位（`Some` ⇒ 下一次 [Words::word] 不再问底层）。
```

### `L118` — fn new(src: &'a mut dyn FnMut() -> u64) -> Self
- Scope: `impl <'a> Words<'a>`

```rust
/// 从一个 `FnMut() -> u64` 建字流。
```

### `L123` — fn word(&mut self) -> u32
- Scope: `impl <'a> Words<'a>`

```rust
/// 取 **1 个 u32 字**（对应 `0x4ef193` 那次 4 字节读 + 游标 +1）。
```

### `L135` — fn u64(&mut self) -> u64
- Scope: `impl <'a> Words<'a>`

```rust
/// 取 **1 个 u64 = 2 个字**（对应 `0x502b20` 的 8 字节读 + 游标 +2）。
```

### `L142–L143` — fn normal(&mut self) -> f64
- Scope: `impl <'a> Words<'a>`

```rust
/// 取一个 `N(0,1)`。0x4625b0 快路径吃两个 u32，楔形与尾部会继续读。
/// 旧种子 [58; 32] 的一次末桶拒绝共消耗三个 u64，见 tools/normal_oracle.py。
```

### `L149` — fn sign(&mut self) -> i32
- Scope: `impl <'a> Words<'a>`

```rust
/// 抽一个"随机 int"只看**符号**（`test %ebp,%ebp` + `js`，32 位寄存器）⇒ 吃 1 个字。
```

### `L170–L178` — fn random_length(next: &mut dyn FnMut() -> u64) -> i32

```rust
/// 抽一个函数长度（token 数）。
///
/// 二进制里是 `trunc(N(0,1) * 5.0 + 10.0)`（`0x4ef08e` 的 `mulsd 5.0` +
/// `0x4ef096` 的 `addsd 10.0` + `0x4ef0b2` 的 `cvttsd2si`；
/// 中间那两个 `maxsd/minsd` 只是 i32 上下界，防截断溢出）。
///
/// 正态取负或很小时会得到 ≤0 的长度。⚠️ **不要 `.max(1)`**：二进制
/// `0x4ef0bf test %ebx,%ebx` / `0x4ef0c1 jle 0x4ef2e0` 对 `n <= 0` 直接返回**空 Vec**，
/// 由调用方的补齐（`0x4ee0e0`）救回来。
```

### `L183` — fn random_length_w(w: &mut Words<'_>) -> i32

```rust
/// [`random_length`] 的字流版。
```

### `L188–L191` — fn draw_tag(next: &mut dyn FnMut() -> u64, mode: VarMode) -> Function

```rust
/// 抽一个 tag（不含常数的取值）。
///
/// 对应二进制 `FUN_004ef020` 里的 `idx = u32 % 85` 加区间比较（`0x4ef1b0`–`0x4ef1be`）；
/// **只吃 1 个字**。
```

### `L196` — fn draw_tag_w(w: &mut Words<'_>, mode: VarMode) -> Function

```rust
/// [`draw_tag`] 的字流版。
```

### `L201` — fn draw_token(next: &mut dyn FnMut() -> u64, mode: VarMode) -> Token

```rust
/// 抽一个完整 token；抽到常数时按 `N(0,1) × 10.2` 取值（常数还要再吃 2 个字）。
```

### `L206` — fn draw_token_w(w: &mut Words<'_>, mode: VarMode) -> Token

```rust
/// [`draw_token`] 的字流版。
```

### `L211–L227` — fn mutate(tokens: &mut Vec<Token>, next: &mut dyn FnMut() -> u64) -> bool

```rust
/// 变异算子（`FUN_004ee720`，见 `docs/73`）。
///
/// 在 token 序列上挑一个"值 token"（`x` / `y` / 常数），然后：
///
/// * 挑到常数   → 一半概率原地乘 `(1 + N(0,1))`（这就是常数漂移的来源），
///                一半概率换成新的 `N(0,1)×10.2`；
/// * 挑到 `y` / `x` → 把它**包一层**：`v` 变成 `(op const v)`，
///   `op` 按 50/25/25 取 `+` / `*` / `/`，`const` 仍是 `N(0,1)×10.2`。
///
/// `y` 分支原本我以为是"只插一个常数"，那样会得到 `const y`（两个值相邻，
/// 在前缀式里非法）。重读伪代码后发现它**后面接着同一段包一层逻辑**，
/// 所以 `y` 与 `x` 走同一条路，见 `docs/73` §5.1。
///
/// 抽样粒度（`docs/06-verification.md` (6-77)）：位置下标吃 **2 个字**（`0x4ee7e3 call 0x502b20`），
/// 之后的符号判定各吃 **1 个字**（`0x4ee99e`/`0x4eea79`/… 都是 `test %ebp,%ebp` + `js`）。
///
/// 返回是否真的改动了序列，便于调用方统计。
```

### `L232` — fn mutate_w(tokens: &mut Vec<Token>, w: &mut Words<'_>) -> bool

```rust
/// [`mutate`] 的字流版。
```

### `L239–L241`

```rust
// ---------------------------------------------------------------------------
// 结构还原版 AI（docs/67、docs/75、docs/76）
// ---------------------------------------------------------------------------
```

### `L243` — struct Params

```rust
/// 六档难度的 GA 参数（**实测**：从 `FUN_0061b440` 的实参直读，见 `docs/67`）。
```

### `L246` — `struct Params`

```rust
/// 每回合的代数（外层循环次数）。
```

### `L248` — `struct Params`

```rust
/// 普通搜索为槽数 × 每槽候选数，旧搜索直接传入槽数。
```

### `L250–L253` — `struct Params`

```rust
/// **每个槽位的个体数**（反汇编 `cfg+0x78`）：1 个克隆 + 4 个工厂子代。
///
/// 早期文档把它误标为"精英数 5"；`docs/95` 已证明精英是**比例**（每代保留前
/// `种群/5` = 20% 个），而这个 5 是每槽个体数。
```

### `L255` — `struct Params`

```rust
/// 复杂度硬上限（`V > limit` 罚 5e7），六档 5/5/10/15/25/200。
```

### `L260–L261` — fn for_mode(self, mode: VarMode) -> Self
- Scope: `impl Params`

```rust
/// 将六档表或关卡表中的普通模式总数换成实际入口的候选数。
/// `0x47a3d3` 只取槽数，旧算法不会为每槽再生成四个子代。
```

### `L270–L273` — fn params(level: u8) -> Params

```rust
/// 难度 1..=6 → 实测参数。越界按 6 处理。
///
/// ⚠️ 这是**运行时对某一台机器上六次求值**的实测组合（`docs/AI.md` §1），
/// 不是"关卡难度值 → 参数"的映射。真链路见 [`difficulty_params`]。
```

### `L286–L331` — fn difficulty_params(difficulty: u32) -> Params

```rust
/// **关卡难度值 → GA 参数**（真链路）。`docs/147` §2 逐条给地址。
///
/// 难度值来自 `bot_added_event` 的载荷 `+0x10`（`0x4a0882`/`0x4a6d62` 两处写入，
/// 每关一个立即数：`3 / 25 / 50 / 100 / 250`），由 `0x3e3d75` 收到后**分档**：
///
/// ```text
/// 3e3d95  mov  ecx,0xa            ; s = 10
/// 3e3d9a  mov  r9d,0x5            ; limit = 5
/// 3e3da0  cmp  r14d,0x4
/// 3e3da4  jb   <写表>              ; d < 4   ⇒ (s=10, limit=5)
/// 3e3daa  mov  ecx,0x14           ; s = 20
/// 3e3daf  cmp  r14d,0xb
/// 3e3db3  jb   <写表>              ; d < 11  ⇒ (s=20, limit=5)
/// 3e3db9  cmp  r14d,0x1a
/// 3e3dbd  jae  3e456d             ; d >= 26 ⇒ 下面一段
/// 3e3dc3  mov  ecx,0x1e           ; s = 30
/// 3e3dc8  mov  r9d,0xa            ; limit = 10
/// 3e456d  cmp  r14d,0x65
/// 3e4571  jae  3e458d             ; d >= 101
/// 3e4573  mov  ecx,0x28           ; s = 40
/// 3e4578  mov  r9d,0xf            ; limit = 15
/// 3e458d  cmp  r14d,0xfb
/// 3e4594  mov  eax,0x19           ; 25
/// 3e4599  mov  r9d,0xc8           ; 200
/// 3e459f  cmovb r9d,eax           ; d < 251 ⇒ limit = 25，否则 200
/// 3e45a3  mov  ecx,0x32           ; s = 50
/// ```
///
/// 然后一次写表：`0x3e45cd call 0x478fc0(self, key, 难度, s, 5, limit)` ——
/// 注意第 3 个参数就是**难度值本身**，它在 `0x478fda` 起被原样搬进
/// `[rsp+0xe0]`，最终成为表项里的"代数"（`0x479ce5` 把 16 字节搬进 payload+0x70，
/// 驱动 `0x51b459` 再从那里读代数）。
///
/// ⇒ **难度值就是代数**；只有 `种群` 与 `复杂度上限` 按区间取档。
/// 这也解释了 `docs/118` §12.4 那个"关 12 的 `50` 对不上任何一列"：
/// `50` 落在 `26..=100` 那一档 ⇒ 代数 **50**、种群 **200**、上限 **15**，
/// 这个组合在六档表里不存在（六档表只测了 3/10/25/100/250/1000 这几个点）。
///
/// | 难度值 d | 代数 | s = 种群/5 | 种群 | 每槽 | 上限 |
/// |---|---|---|---|---|---|
/// | `0..=3` | d | 10 | 50 | 5 | 5 |
/// | `4..=10` | d | 20 | 100 | 5 | 5 |
/// | `11..=25` | d | 30 | 150 | 5 | 10 |
/// | `26..=100` | d | 40 | 200 | 5 | 15 |
/// | `101..=250` | d | 50 | 250 | 5 | 25 |
/// | `>=251` | d | 50 | 250 | 5 | 200 |
```

### `L349–L358`

```rust
// ---------------------------------------------------------------------------
// 两阶段评分（`docs/97-two-phase-scoring.md`）
// ---------------------------------------------------------------------------
//
// 反汇编（vaddr；Ghidra = vaddr + 0x100000）：
//   * 每个个体先做**粗评** step=0.5（`0x51bc8b` / `0x51c0c1` 的 `movq 0x19f6d0`）；
//   * 代末排序 + 截断后，**前 3 名**再做**精评** step=0.01
//     （`0x51c3ab` / `0x51c6e6` / `0x51c9a0` 的 `movsd 0x19f110`，三段展开、非循环）；
//   * 精评与粗评"不一致"就把该条**整条换成新的随机函数**
//     （判据 `0x51c3b8`–`0x51c3e4`；换新 `0x4ef020`/`0x4ee0e0`/`0x4ee720`，从 `0x51c3ea` 起）。
```

### `L360` — const COARSE_STEP: f64 = 0.5

```rust
/// 粗评步长。反汇编 `0x51bc8b` / `0x51c0c1` 读常量 `0x19f6d0` = 0.5。
```

### `L363` — const FINE_STEP: f64 = 0.01

```rust
/// 精评步长。反汇编 `0x51c3ab` / `0x51c6e6` / `0x51c9a0` 读常量 `0x19f110` = 0.01。
```

### `L366–L370` — const FINE_RANKS: usize = 3

```rust
/// 精评的条数 = **前 3 名**。
///
/// 反汇编里**没有**"3"这个立即数：是三段展开的代码，各自带 `len > rank` 的守卫
/// （`0x51c451 cmpq $0x0` / `0x51c78c cmpq $0x2` / `0x51ca46 cmpq $0x3`）。
/// 也没有配置字段控制它 —— 3 是硬编码。
```

### `L373–L375` — const CONSISTENCY_TOL: f64 = 0.5

```rust
/// "一致"判定的距离容差 = 0.5。
///
/// 反汇编 `0x51c3dc ucomisd 0x19f6d0`：**与粗评步长复用同一个常量 0.5**。
```

### `L378` — const DIST_SENTINEL: f64 = 1_000_000.0

```rust
/// 没有未命中敌人提供更小距离时的哨兵值。常量 `0x19fb30` = 1e6（`0x51ab35` / `0x51afe7` 写入）。
```

### `L381–L383` — const TEAM_UNKNOWN: u8 = 2

```rust
/// 队伍字节的"查不到"值 = **2**（`0x51a9ec mov bpl,0x2` / `0x51ac06 mov r15b,0x2` 的初值）。
///
/// 队伍字节 `0`/`1` 是两方；`2` 是"这张表里没有这个 id"（无主实体 / 训练靶）。
```

### `L386–L406` — fn is_friendly(entity_team: u8, shooter_team: u8) -> bool

```rust
/// 命中一个实体算"敌人"（`+1`）还是"自己人"（`−1`）。
///
/// **逐位**依据（`docs/06-verification.md` (6-128.2)，两条分支的实际指令）：
///
/// ```text
/// 51ae21  cmp  r15b,0x2          ; 实体侧队伍字节 == 2 ?
/// 51ae25  jne  51ae35
/// 51ae27  cmp  byte [rsp+0x18],0x2   ; 射手侧 == 2 ?
/// 51ae31  je   51ae4c            ; 都是 2 ⇒ 自己人（dec）
/// 51ae33  jmp  51ae5d            ; 否则   ⇒ 敌人（inc）
/// 51ae35  cmp  byte [rsp+0x18],0x2
/// 51ae3f  je   51ae5d            ; 射手无主 ⇒ 敌人（inc）
/// 51ae41  xor  r15b,[rsp+0x18]   ; 两边都查得到 ⇒ 比最低位
/// 51ae46  test r15b,0x1
/// 51ae4a  jne  51ae5d            ; 不同 ⇒ 敌人（inc）
/// 51ae4c  dec  ...               ; 相同 ⇒ 自己人（dec）
/// ```
///
/// ⚠️ 注意"比最低位"这条**不是**相等判断：两方字节是 `0`/`1` 时它与"相等"等价，
/// 但 `(0,2)` 这种组合二进制判"敌人"（`2` 走特例分支）、`(2,2)` 判"自己人"。
/// 我方按指令原样实现，没有换成语义上更"自然"的 `a == b`。
```

### `L417–L420` — fn team_of(teams: &[(i64, u8)], id: i64) -> u8

```rust
/// 从扁平队伍表里查一个实体的队伍字节（查不到 ⇒ [`TEAM_UNKNOWN`]）。
///
/// 真值是 hashmap（`0x47dec0` 算 SipHash13），这里是线性扫 —— 表只有场上实体那么多条，
/// 语义（命中/未命中）相同。
```

### `L429` — enum Phase

```rust
/// 评分阶段。两阶段**共用同一个评分核心**（`0x51a750`），只有 `step` 不同。
```

### `L432` — `enum Phase`

```rust
/// 粗评：种群里每一个个体都做一次。
```

### `L434` — `enum Phase`

```rust
/// 精评：只有代末前 3 名做。
```

### `L439` — fn step(self) -> f64
- Scope: `impl Phase`

```rust
/// 该阶段的采样步长（也正是评分核心的第 1 个 SSE 参数 `xmm0`）。
```

### `L448–L471` — struct Evaluation

```rust
/// 一次评分的 **4 个分量**，逐字段对应评分核心的 **24 字节 sret 结构体**。
///
/// **`逐位` 判据（2026-11-26，T32 复核）**——评分核心 `0x51a750` 对 sret 指针 `%rcx`
/// 的四个写回点，就是四个字段的偏移与宽度：
///
/// ```text
/// 0x51b10d  movsd  qword ptr [rcx],      xmm1   ; +0x00  f64  = score
/// 0x51b11d  movsd  qword ptr [rcx + 8],  xmm0   ; +0x08  f64  = dist
/// 0x51b111  mov    dword ptr [rcx + 0x10], eax  ; +0x10  u32  = hits
/// 0x51b114  mov    dword ptr [rcx + 0x14], esi  ; +0x14  u32  = esi（见下）
/// 0x51b122  add    rsp, 0x168                    ; 函数尾：sret 由调用方提供
/// ```
///
/// **尺寸上下界夹逼**（`推断` 档，T32）：
///
/// * 下界：最后一个写回是 `[rcx+0x14]` 宽 4 ⇒ 结构至少 `0x18` = **24 字节**；
/// * 上界：调用点 `0x51bc93`（在 `0x51b440` 内）用 `lea rdi,[rsp+0x170]` 传 sret，
///   调用后**只拷 24 字节**出去 —— `0x51bce5 movdqu xmm0,[rsp+0x170]`（16 字节）+
///   `0x51bcf4 mov rdx,[rsp+0x180]`（8 字节），落进个体的 `+0x18` / `+0x28`。
///   ⇒ 24 字节。
///
/// ⚠️ **本轮补上的第 4 个字段**：改动前本结构体只有前三个字段（20 字节逻辑大小，
/// 靠 `f64` 的 8 字节对齐被补齐到 24）——**大小碰巧对、字段数不对**。这类偏差
/// 不会让任何测试变红，但它是源码级的（使用者读源码会以为评分只有三个分量）。
```

### `L475–L476` — `struct Evaluation`

```rust
/// 排序键（sret `+0x00`）。有效命中按有符号数计，每次 2e6，扣除距离、
/// `V²/100` 和超限罚分。有效命中为正时另扣 `esi × (step × 100)`，见 [`score_from_terms`]。
```

### `L478` — `struct Evaluation`

```rust
/// 距离项 `d`（sret `+0x08`）。初值 [`DIST_SENTINEL`]，仅对未命中的敌人取 min。
```

### `L480` — `struct Evaluation`

```rust
/// 命中数项（sret `+0x10`）：适应度里乘 2e6 的整数。
```

### `L482–L492` — `struct Evaluation`

```rust
/// 第 4 分量（sret `+0x14`，u32）。**原版字段名未知**（二进制里只看到它被 `%esi` 写），
/// 这里按寄存器命名以便回溯。
///
/// 语义（`docs/06-verification.md` (6-78.3) 的指令链）：它是评分遍历"开火结果项"时累加出来的计数器，
/// 只由 `kind == i64::MIN+3` 那种结果项的 `payload >> 32` 累加
/// （唯一累加点 `0x51acc8 add %eax,[rsp+0x34]`，随后 `0x51b06f mov esi,[rsp+0x34]`）；
/// 分数里只以 `−(esi·step·100)` 出现，且**只在"有效命中数 > 0"时加**
/// （`0x51b087 jle 0x51b0a5` 跳过整块）。
///
/// `0x3c4c80` 的穿障计数分支产生此值。统计首个命中点之前的受阻采样点，
/// 没有命中时统计整个路径。角色是否开启此分支取决于前几次选中的函数。
```

### `L497–L500` — fn scalar(score: f64) -> Self
- Scope: `impl Evaluation`

```rust
/// 只有分数的退化评价：`dist` 恒为哨兵、`hits` 恒为 0。
///
/// 用它包装"与步长无关"的测试用适应度时，两阶段判据**永不触发**，
/// 行为与改动前的单次评分完全一致（老测试就是这么过的）。
```

### `L505–L521` — fn consistent_with(self, coarse: &Evaluation) -> bool
- Scope: `impl Evaluation`

```rust
/// 精评结果与粗评是否"一致"（= 保留该个体）。
///
/// 逐条对应 `0x51c3b8`–`0x51c3e4`：
///
/// ```text
/// 51c3b8  mov  0x108(%rsp),%eax      ; eax = 精评 sret+0x10 = hits
/// 51c3bf  cmp  0x38(%rsp),%eax       ; 与粗评存下的 hits（个体 +0x28）
/// 51c3c3  jne  <换新>                 ; 1) 命中数不同 → 不一致
/// 51c3c5  movsd 0x100(%rsp),%xmm0    ; xmm0 = 精评 sret+0x08 = dist
/// 51c3ce  subsd 0x30(%rsp),%xmm0     ; − 粗评存下的 dist（个体 +0x20）
/// 51c3d4  andpd <0x19c050>           ; |Δ|
/// 51c3dc  ucomisd 0x19f6d0           ; 与 0.5 比较
/// 51c3e4  jbe  <一致>                ; 2) |Δ| <= 0.5 → 一致
/// ```
///
/// 注意 `jbe`：`ucomisd` 遇到 NaN 会置 ZF/CF，因此 **NaN 也算"一致"**
/// —— 这里用 `!(… > tol)` 而不是 `… <= tol` 来保持同样的语义。
```

### `L530–L533` — fn scalar_scorer<F>(mut f: F) -> impl FnMut(&[Token], Phase) -> Evaluation

```rust
/// 把"只看 token、与阶段无关"的标量适应度包装成两阶段评分器。
///
/// 迁移用：老的 `FnMut(&[Token]) -> f64` 直接套一层即可继续喂给
/// [`next_generation`] / [`evolve`]，且两阶段判据永不触发（行为不变）。
```

### `L541–L549` — struct Individual

```rust
/// 一个个体：token 序列 + 一次评分的 **4 个分量**。
///
/// 字段布局与二进制里 **48 字节**的个体逐一对应（`docs/97` §2；T32 复算了拷贝点）：
/// `MathFunction`（24 字节，cap/ptr/len），接着 `score`(`+0x18`)、`dist`(`+0x20`)、
/// `hits`(`+0x28`)、`esi`(`+0x2c`)，共 48 字节。
///
/// `逐位` 判据：`0x51bcaf` 起用 `rcx = n*3*16`（= `n*48`）算步长，
/// 再把 sret 的 24 字节原样拷进 `+0x18` / `+0x20` / `+0x28` 三个槽
/// （`0x51bce5 movdqu [rsp+0x170]` + `0x51bcf4 mov rdx,[rsp+0x180]`）。
```

### `L553` — `struct Individual`

```rust
/// 0x478727、0x4789b3、0x4789dc 将首 24 字节直接交给 to_string_recursive。
```

### `L555` — `struct Individual`

```rust
/// 排序键（个体 `+0x18` ← 评分结果 `+0x00`）。排序比较器读的就是这个字段。
```

### `L557` — `struct Individual`

```rust
/// 距离项（个体 `+0x20` ← 评分结果 `+0x08`）。
```

### `L559` — `struct Individual`

```rust
/// 命中数项（个体 `+0x28` ← 评分结果 `+0x10`）。
```

### `L561–L565` — `struct Individual`

```rust
/// 第 4 分量（个体 `+0x2c` ← 评分结果 `+0x14`）。语义见 [`Evaluation::esi`]。
///
/// 二进制是**一次 8 字节拷贝**把 `{hits, esi}` 一起写进去的
/// （`0x51bcfc mov [rax+rcx+0x28], rdx`）——所以这两项在个体里也是一个
/// 8 字节整体，我们按两个 `u32` 落位，偏移一致。
```

### `L570` — fn new(tokens: Vec<Token>) -> Self
- Scope: `impl Individual`

```rust
/// 还没评过分的新个体（分数 0、距离项取哨兵、命中 0）。
```

### `L575` — fn with_evaluation(tokens: Vec<Token>, eval: Evaluation) -> Self
- Scope: `impl Individual`

```rust
/// 带上一次评分结果的个体。
```

### `L580` — fn evaluation(&self) -> Evaluation
- Scope: `impl Individual`

```rust
/// 取出评分四元组（用于两阶段比对）。
```

### `L590` — fn set_evaluation(&mut self, eval: Evaluation)
- Scope: `impl Individual`

```rust
/// 记下一次评分结果。
```

### `L599` — fn arity(tag: Function) -> i64

```rust
/// token 的"需要的操作数"：值 0、二元 2、一元 1。
```

### `L608` — fn is_well_formed(tokens: &[Token]) -> bool

```rust
/// 是不是一棵完整、合法的前缀表达式。
```

### `L621–L633` — fn repair(tokens: &mut Vec<Token>, mode: VarMode, next: &mut dyn FnMut() -> u64)

```rust
/// 装配 / 补齐（`FUN_004ee0e0`，vaddr **`0x4ee0e0`**；Ghidra `0x5ee0e0`）。
///
/// 两步（`docs/13` §6 / §20.3，T23 已升到 `逐位`）：
///
/// 1. **截断**：用"还缺几个操作数"的计数器走一遍，`need` 归零就截断到那一格；
/// 2. **补齐**：还缺时按 `rand % 50` 追加叶子 —— `<25` 常数 `N(0,1)×10.2`（50%）、
///    `25..41` 是 `x`（34%）、`42..49` 是 `mode & 1`（Normal 仍是 `x`、DiffEq 是 `y`，16%）。
///
/// 抽样粒度：`rand % 50` 吃 **1 个字**（`0x4ee223` 的 4 字节读 + 游标 +1），
/// 常数那一支再吃 2 个字（`normal`）。
///
/// ⚠️ 名字：二进制里这是**独立的一步**，生成器（`0x4ef020`）**不做**它，
/// 是调用方（工厂的两条路、代内随机新生、代末精评换新）在生成之后调的。
```

### `L638` — fn assemble_w(tokens: &mut Vec<Token>, mode: VarMode, w: &mut Words<'_>)

```rust
/// [`repair`] 的字流版。
```

### `L643–L648` — fn random_function(next: &mut dyn FnMut() -> u64, mode: VarMode) -> Vec<Token>

```rust
/// 历史实验接口，只抽原始片段。完整候选见 [`FunctionRandomizer::create_random_function`]。
/// 抽一个随机 token 流：先按 `trunc(N(0,1)×5+10)` 定长度，再抽那么多个 token。
///
/// 就是二进制 `FUN_004ef020`（vaddr `0x4ef020`）**本体**：
/// **不补齐**（补齐是调用方单独一步，`docs/06-verification.md` (6-73.5) 第 5 条），
/// 且 `n <= 0` 时返回**空 Vec**（`0x4ef0bf test %ebx,%ebx` / `0x4ef0c1 jle 0x4ef2e0`）。
```

### `L653` — fn gen_tokens_w(w: &mut Words<'_>, mode: VarMode) -> Vec<Token>

```rust
/// [`random_function`] 的字流版（= `0x4ef020`）。
```

### `L658–L661` — fn random_individual(next: &mut dyn FnMut() -> u64, mode: VarMode) -> Vec<Token>

```rust
/// "造一个随机个体" = 生成（`0x4ef020`）+ 装配（`0x4ee0e0`）两步。
///
/// 代内缺槽（`0x51b90f` → `0x51b923`）、代末换新（`0x51c3f6` → `0x51c40a`）
/// 在这两步之后还会做一次微调。
```

### `L666` — fn random_individual_w(w: &mut Words<'_>, mode: VarMode) -> Vec<Token>

```rust
/// [`random_individual`] 的字流版。
```

### `L673–L674` — fn cross_from(parent: &[Token], mode: VarMode, next: &mut dyn FnMut() -> u64) -> Vec<Token...

```rust
/// 单独调用 `0x4ee3a0` 中的片段替换分支，不消耗选分支的第一字。
/// `0x4ee5c9` 收集的是被移除的区域，送入装配的是替换后的父代。
```

### `L679` — fn cross_from_w(parent: &[Token], mode: VarMode, w: &mut Words<'_>) -> Vec<Token>

```rust
/// [`cross_from`] 的字流版。
```

### `L684–L685` — fn crossover(

```rust
/// 旧的两父代交叉，**保留但不再用于工厂**（游戏里没有两个父代，`docs/99` §2）。
/// 仅供测试与历史对照。
```

### `L706–L719` — fn fine_pass<F>(

```rust
/// 代末收尾：**前 3 名用 0.01 精评，不一致就整条换新**（反汇编 `0x51c3ab`–`0x51ca4f`）。
///
/// 三件必须照抄的行为（`docs/97` §3）：
///
/// 1. **不写回**：精评分数不覆盖个体的粗评分数 —— 一致时什么都不做
///    （`0x51c3e4 jbe 0x51c499`，只有释放临时 token 向量的代码），
///    不一致时也只覆写 token 向量那 24 字节（`0x51c480`–`0x51c495`），
///    `+0x18/+0x20/+0x28` 的旧粗评值留在原地。
/// 2. **整条换新**：新个体 = `makeRandomFunction → 构造/补齐 → 变异`
///    （`0x51c3f6` / `0x51c40a` / `0x51c44c`），与槽循环里"存活数不够"的随机分支
///    （`0x51b90f` / `0x51b923` / `0x51b95c`）是**同一套调用、同样的 RNG 消耗**。
/// 3. **换的是该名次本身**：第 0/1/2 名分别顶掉 `survivors[0]/[1]/[2]`
///    （写回点 `0x51c468`、`0x51c79b`、`0x51ca5d`，偏移 `+0x00/+0x30/+0x60`），
///    不是"丢掉一条再补一条到队尾"。
```

### `L729` — `fn fine_pass<F>(`

```rust
// 反汇编：三名各来一次 `call 0x51a750`，xmm0 = 0.01
```

### `L733` — inline: `continue;`

```rust
// 一致 → 保留粗评结果，什么都不写
```

### `L735–L736` — `fn fine_pass<F>(`

```rust
// 不一致 → 整条换新：生成（0x4ef020）→ 装配（0x4ee0e0）→ 变异（0x4ee720）
// （三个调用点成对出现：0x51c3f6 / 0x51c40a / 0x51c44c，`docs/97` §3）
```

### `L738` — `fn fine_pass<F>(`

```rust
// 注意：分数字段保持旧值（反汇编只覆盖 Vec 的 ptr/len/cap）。
```

### `L742` — fn factory_child(parent: &[Token], mode: VarMode, next: &mut dyn FnMut() -> u64) -> Vec<To...

```rust
/// `0x4ee3a0`。同一父代的各个子代独立选择微调或片段替换。
```

### `L747` — fn factory_child_w(parent: &[Token], mode: VarMode, w: &mut Words<'_>) -> Vec<Token>

```rust
/// [`factory_child`] 的字流版。
```

### `L752–L769` — fn next_generation<F>(

```rust
/// 走一代。
///
/// 与二进制 `FUN_0061b440` 的代末顺序一致（`docs/95`、`docs/97`）：
///
/// ```text
/// 槽 i ∈ [0, s)：1 个克隆重评（0x51bc8b @0.5）+ (per_slot−1) 个工厂子代（0x51c0c1 @0.5）
/// ⇒ 共 s × per_slot = 种群 个个体，每个都做一次粗评
/// 降序排序（0x51cb6f）→ 截断到前 s 个（0x51c208）
/// 前 3 名精评 @0.01（0x51c3b3 / 0x51c6ee / 0x51c9a8），不一致就整条换新
/// ```
///
/// **返回值是 `s = 种群/per_slot` 个存活者（已排序）**，不是整代 `种群` 个
/// —— 二进制里截断之后数组就只剩 s 个，下一代的槽循环按槽号取 `prev[0..s]`。
/// （改动前这里返回整代 `种群` 个，是本次修正的一部分，见 `docs/97` §6。）
///
/// 开局也通过此循环生成父代。传入上一轮存活者时按原顺序取，不看旧分数。
/// `score` 接收未修正的候选。带坐标修正的入口见
/// [`GraphwarFunctionEvolutionator::calculate_functions`]。
```

### `L783–L786` — fn next_generation_w<F>(

```rust
/// [`next_generation`] 的字流版。
///
/// 一次进化只建**一个** [`Words`]（二进制全程只有一个 RNG 状态、游标连续推进），
/// 所以跨代、跨 "1 个字 / 2 个字" 的抽样都不会错位。
```

### `L800` — fn generation_with_lengths<F>(

```rust
/// 解释器仅额外记录替换成常量 0 之前的长度。
```

### `L818` — `fn generation_with_lengths<F>(`

```rust
// 0x51b829 / 0x51b900。空种群与缺少部分槽走同一路径。
```

### `L826–L827` — `fn generation_with_lengths<F>(`

```rust
// 0x51b993 / 0x51bdd7。每个子代都取原父代的简化结果。
// simplify_recursive 无随机读，故一槽只需生成一次这份副本。
```

### `L835–L836` — `fn generation_with_lengths<F>(`

```rust
// 0x51ba44 / 0x51bea1。先对未修正序列判长，超长改成常量 0。
// 评分器还会对修正后的长度独立扣分，两个判断不能合并。
```

### `L846` — `fn generation_with_lengths<F>(`

```rust
// 代末：降序排序 + 只留前 s 个（0x51c1e2 → 0x51cb6f 分派 → 0x51c208 截断）
```

### `L850` — `fn generation_with_lengths<F>(`

```rust
// 前 3 名精评 + 纠偏（0x51c3ab 起）
```

### `L855–L857` — fn evolve<F>(

```rust
/// 跑满 `params.generations` 代，返回**存活者**（`种群/per_slot` 个，按分数降序）。
///
/// 这就是"一回合思考"的骨架：调用方负责提供初始种群与两阶段评分器。
```

### `L871–L902` — const GAME_TIME_BUDGET_SECS: f64 = 25.0

```rust
/// 真游戏的每回合墙钟上限，单位秒（反汇编 `0x51b7cf`：`cmp $0x19`）。
///
/// 终止条件是「代数到顶 ∨ elapsed > 25 s」取先到，**两者共用同一出口**，
/// 所以调用方无法得知是否被截断（`docs/93`）。难度 6（1000 代）在实际机器上
/// 通常会撞到它：实测期望 253000 次评分，只跑到 217580 / 234278。
///
/// ## T115 复核到的完整判据（`docs/06-verification.md` (6-162)）
///
/// 上面那行"`cmp $0x19`"只说了一半。整个判据是 **6 条指令的字典序比较**：
///
/// ```text
/// 0x51b7cd  call rax              ; rax = [GOT 0x8f3a20] = 读时钟（返回 rax=秒, edx=纳秒/次秒）
/// 0x51b7cf  cmp  rax, 0x19        ; == 25 ?
/// 0x51b7d3  jne  0x51b7e0
/// 0x51b7d5  test edx, edx
/// 0x51b7d7  je   0x51b7ea        ; (25, 0) ⇒ 还没超预算
/// 0x51b7d9  jmp  0x51cc4d        ; (25, >0) ⇒ 超了
/// 0x51b7e0  cmp  rax, 0x19
/// 0x51b7e4  ja   0x51cc4d        ; > 25 ⇒ 超了
/// ```
///
/// ⇒ 25 是**立即数 `0x19`**（整数），不是 `.rodata` 里的 f64 `25.0` —— 所以
/// `tools/heavy2_xrefs.py --who 0x19fbc8`（唯一一份 f64 25.0）的三处引用
/// **一处在 AI 链上都没有**（`0x3c2898`/`0x3c2ae1` 是采样器的 `|x|<=25`，`0x3f2002` 是障碍半径）。
/// `tools/evolution_search_oracle.py` 用 CLOCK_MONOTONIC 复核了秒与纳秒边界。
///
/// **变体 B（`calculate_functions_old`，`0x51d080`）里有同一份判据、同一个时钟槽**：
/// `0x51d396 call rcx`（`rcx = [GOT 0x8f3a20]`）→ `0x51d398 cmp rax,0x19` →
/// `0x51d39c jne` / `0x51d39e test edx,edx` / `0x51d3a0 je 0x51d3b1` /
/// `0x51d3a7 cmp rax,0x19` / `0x51d3ab ja 0x51e543`（超预算出口）。
/// 也就是说**两个变体共用同一条 25 单位预算判据**，且都放在**循环 SCC 头部**
/// （= 每轮迭代顶部查一次）。
```

### `L905–L913` — const VARIANT_B_STEP_COARSE: f64 = 0.5

```rust
/// 变体 B `calculate_functions_old`（`0x51d080`）两阶段评分用的**步长**。**观测**档。
///
/// 依据：`0x51d958 movsd xmm0,[0.5]` 与 `0x51e20b movsd xmm0,[0.5]` 都把 **0.5** 放进
/// `xmm0` 后 `call 0x51a750`（`score_function`）；`0x51dcc6 movsd xmm0,[0.01]` 放 **0.01**。
/// `score_function` 的 `xmm0` 就是它写进 config `+0x18` 的**采样步长**
/// （`0x51a98e movq xmm0,[rsp+0x78]` → `0x51a994 movq [ctx+0x18],xmm0`，`docs/147` §4.1）。
///
/// ⇒ **0.5 不是 λ（变异率），是粗评步长**；0.01 是精评步长。变体 B 的结构是
/// 「粗评（0.5）筛 → 精评（0.01）定」两阶段，**不是**"每代跑一次评分"。
```

### `L915` — const VARIANT_B_STEP_FINE: f64 = 0.01

```rust
/// 见 [`VARIANT_B_STEP_COARSE`]。
```

### `L918–L938` — fn variant_b_converged(

```rust
/// 变体 B 的**粗精评一致/选中判据**。**观测**档（6 条指令逐条对得上）。
///
/// 真机器码（`0x51dcd3` 起，紧跟在精评 `0x51dcc6 call score_function` 之后）：
///
/// ```text
/// 0x51dcd3  mov  eax, [rsp+0x250]     ; 精评回来的"计数/标签"分量
/// 0x51dcda  cmp  eax, [rsp+0x38]      ; 与上一轮的同一个分量比
/// 0x51dcde  jne  0x51dd09             ; 不一致 ⇒ 继续检查下个候选
/// 0x51dce0  movsd xmm0, [rsp+0x248]   ; 精评四元组 +8 = dist
/// 0x51dce9  subsd xmm0, [rsp+0x30]    ; 减候选粗评的 dist
/// 0x51dcef  andpd xmm0, [abs 掩码]    ; |Δ|（符号位清零）
/// 0x51dcf7  movsd xmm1, [0.5]
/// 0x51dcff  ucomisd xmm1, xmm0        ; 0.5  vs  |Δ|
/// 0x51dd03  ja   0x51e2d7             ; |Δ| < 0.5 ⇒ 接受候选，进入本轮收尾
/// ```
///
/// ⇒ **一致 = hits 相等 ∧ |Δdist| < 0.5**（严格小于；NaN 时 `ucomisd` 置 CF=ZF=1，
/// `ja` 不成立 ⇒ 不收敛，与 Rust 的 `<` 对 NaN 为 false 同义）。
///
/// 阈值 0.5 与上面的粗评步长**同为 0.5**，但**是两个不同的用途**（一个是采样步长、
/// 一个是距离容差）：`.rodata 0x19f6d0` 那一份 f64 被 3 处引用，`0x51dcf7` 是容差那处。
```

### `L949` — fn evolve_with_budget<F>(

```rust
/// 带墙钟预算的进化。`max_secs = None` 表示不限时（测试用，保证可复现）。
```

### `L990` — fn initial_population(p: &Params, mode: VarMode, next: &mut dyn FnMut() -> u64) -> Vec<Ind...

```rust
/// 供实验生成一批输入。真实开局直接把空向量送入代循环。
```

### `L998–L999` — struct GraphwarFunctionEvolutionator

```rust
/// Linux `0x51eb90` / Android `0x415158` 构造的 96 B 进化器。
/// 工作线程拥有独立的管理器快照。头部三个句柄与内部 ShotConfig 共享副本。
```

### `L1013–L1014` — fn new(
- Scope: `impl GraphwarFunctionEvolutionator`

```rust
/// Linux `0x51eb90` 取得五个 Arc 的所有权，逐表上锁、复制、解锁。
/// 顺序由 0x51ec71..0x51f449 的锁字观测确定，两张生命表共用一次锁。
```

### `L1052–L1053` — fn from_context(ctx: &ScoringContext, mode: VarMode, through: bool) -> Self
- Scope: `impl GraphwarFunctionEvolutionator`

```rust
/// 将离线分析用的单射手局面投影到共享结构。扁平接口允许方向和队号
/// 分开指定，按相对敌我关系映射到以队号决定方向的原版表。
```

### `L1090–L1091` — fn score_function(&mut self, prepared: &MathFunction, owner: u32, step: f64) -> Evaluation
- Scope: `impl GraphwarFunctionEvolutionator`

```rust
/// Linux `0x51a750`、Android `0x411ddc`。清表后写入当前射手的函数副本，
/// 结算结果由 `0x51a9a1` 经槽 `0x9bacb0` 调用 `0x3c2bc0` 产生。
```

### `L1096` — fn score_with_contacts(
- Scope: `impl GraphwarFunctionEvolutionator`

```rust
/// 同一次评分也供攻略解释器读取未合并的命中情况。
```

### `L1143` — fn evaluate_candidate(&mut self, tokens: &[Token], owner: u32, phase: Phase) -> Evaluation
- Scope: `impl GraphwarFunctionEvolutionator`

```rust
/// 单个候选的评分入口。每次搜索复用同一张掩膜。
```

### `L1150` — fn calculate_functions(
- Scope: `impl GraphwarFunctionEvolutionator`

```rust
/// Linux 0x51b440，普通模式。捕获的旧种群直接进入代循环。
```

### `L1167–L1168` — fn calculate_functions_old(
- Scope: `impl GraphwarFunctionEvolutionator`

```rust
/// Linux 0x51d080，Android 0x413da0。0x51d10c 从工作线程的函数副本
/// 取当前射手的候选。旧种群随参数移入，0x51e650..0x51e6ac 在返回前释放。
```

### `L1186–L1191` — fn calculate_functions_with_score<F>(
- Scope: `impl GraphwarFunctionEvolutionator`

```rust
/// Linux `0x51b440`，普通模式。由线程移交上一轮存活者，开局为空。
/// 原版 `0x51b71e` 先记时，`0x51b7cd` 每代入口判断是否已经超过 25 秒。
/// 未跑任何一代时原样返回输入，不重评、不排序、不补槽。
///
/// 和旧入口一样，用注入的时钟和随机流复现实验，`score` 接收已修正序列。
/// 逐位对拍见 `tools/evolution_search_oracle.py` 和对应测试。
```

### `L1213–L1243` — fn calculate_functions_old_with_score<F>(
- Scope: `impl GraphwarFunctionEvolutionator`

```rust
/// 原版 `calculate_functions_old`：Linux **`0x51d080`**，arm64 **`0x413da0`**。
///
/// Linux 同流对拍覆盖的序列及评分为**逐位**，跨平台控制流为**观测**。
///
/// * 从函数表取当前候选；仅 `None` 才调用 FunctionRandomizer 的
///   `create_random_region → adjust_tokens → mutate_fine_tune`。`Some([])` 不重生。
///   对应 Windows RVA `0x307e0` 的 `create_random_function`，复用连续 u32 随机字流。
/// * Normal 入口先 `remove_offset`；循环开始前启动计时，每轮顶部检查
///   `elapsed > Duration::from_secs(25)`，等于 25 秒仍执行。代数参数用
///   `p.generations`，候选数用 `p.population`；旧算法不使用 `per_slot`。
/// * 每轮简化当前候选的一份副本；第 0 个候选为未简化当前候选，
///   槽 1..=20 为随机新生+微调，21..=35 为当前候选 `mutate_function`，
///   36 起为简化副本 `mutate_function`（arm64 `0x414798` / `0x4147e4`）。
/// * 每个候选按 0.5 粗评。Normal 评分临时串 = `[ADD] + tokens +
///   [CONST(y0 - evaluate_recursive(tokens, ±x0, 0, 0))]`，不经打印舍入；
///   存入候选表的仍是未修正 tokens。DiffEq 不加修正常数。
/// * 按 score 降序稳定排序；原版 len<21 用插入排序，否则 driftsort。
///   本实现使用 Rust 稳定 `sort_by`，同分保持槽顺序，NaN 比较 panic。
/// * 依次按 0.01 精评，首个 `hits` 相同且 `abs(精.dist-粗.dist)<0.5`
///   的候选替换当前候选，并保留**粗评**四元组。不是比较 score！
///   全部失败则保留原当前候选，不提前终止外层代循环。
/// * 最后再简化并返回长度 **1** 的 Vec<Individual>；尚未选中候选时
///   四元组全零（x86 `0x51d2c4`），不是距离哨兵。
///
/// `now` 为可注入的单调时钟读数，单位 Duration；本函数自行取起点。
/// `score` 是原版 `score_function` 的注入口，接收**已经修正**的 tokens
/// 与采样阶段；不能再给 Normal tokens 添加第二次修正。管理器快照、评分器
/// 和 RNG/时钟通过实参替代原版对象句柄。这是接口适配，非原版签名声明。
/// 随机子段复用已验证的生成/补齐/微调；本次 `mutate_function` 子段通过
/// 现有 40 条同流机器码夹具（token 标签、CONST 有效载荷逐位；非 CONST
/// 未初始化载荷不比较）。完整线程对拍见 `tools/evolution_search_oracle.py`。
```

### `L1298` — fn old_generation_w<F>(

```rust
/// 旧入口的单代循环。所有精评都不一致时保留上代结果。
```

### `L1372` — `mod old_evolution_tests > fn normal_strips_old_offset_then_uses_unrounded_mirrored_correction()`

```rust
// 两个 f64 相减的舍入值；不是十进制 5.1256789 的最近数。
```

### `L1374` — `mod old_evolution_tests > fn normal_strips_old_offset_then_uses_unrounded_mirrored_correction()`

```rust
// 精评的 score 故意不同；判据只比较 hits/dist，且不写回精评四元组。
```

### `L1403` — `mod old_evolution_tests > fn stable_sort_and_fine_rejection_select_next_candidate()`

```rust
// 并列的槽 1 先被精评；0.5 边界拒绝，然后槽 2 通过。
```

### `L1491` — `mod old_evolution_tests > fn mutation_subsegment_matches_existing_machine_code_fixture()`

```rust
// 现有夹具由 ai_gen_parity 的 unicorn 原版调用生成；不改夹具来迁就实现。
```

### `L1530–L1558`

```rust
// ---------------------------------------------------------------------------
// 按士兵的进化层（docs/98 §3 / §7 第 3 条）
// ---------------------------------------------------------------------------
//
// 真链路（`docs/98` §0/§3/§4）：
//
// ```text
// turn_manager 0x463da0   选好本回合的 soldier_id，发 TurnInfo
//   ↓（computer_player_manager 0x4785f0 / 0x47a300）
// AI 入口 0x47a300        为**这一个**士兵跑一次进化（变体 A 0x51b440）
//   ↓
// 0x3f27d0                结果写回共享表
//   ↓
// FunctionInfo{owner_id = soldier_id}
// ```
//
// 三条硬结论（全部有 replay 观测）：
//
// 1. **AI 不选射手**。`soldier_id` 由 [`crate::graphwar_turn_manager::TurnManager`] 先定，本层只接收它；
// 2. **槽按士兵**：`FunctionInfo.owner_id` / `FunctionActive.owner_id` 就是 `soldier_id`，
//    开局每个士兵各收一条**空**函数（`docs/98` §3.1）；
// 3. **每回合重算**：同一士兵**下一次**被轮到时文本又变了（`docs/98` §3.2 的 tick
//    168 / 12269 / 26038 三行）⇒ 写回 = 覆盖，不是"算一次缓存住"。
//
// 因此"同一玩家的两个士兵"各有各的槽，**不共享**；本模块从类型上保证这一点
// （[`SoldierFunctions`] 是 `soldier_id → 槽` 的映射，没有"玩家 → 槽"这一层）。
//
// 0x479520 按玩家取 BotData，再按士兵移动旧种群。0x4785f0 首次只保存胜者。
// 本模块的 SoldierFunctions 保存当前公式，种群记忆由 SoldierBotData 维护。
```

### `L1560` — struct FunctionSlot

```rust
/// 当前士兵的前缀 token。发送时调用 `math_function::to_text`（`0x4ec160`）。
```

### `L1563` — `struct FunctionSlot`

```rust
/// `owner_id` = `soldier_id`（`docs/98` §3.1）。
```

### `L1565` — `struct FunctionSlot`

```rust
/// 这个士兵当前的函数（前缀 token）。空 = 开局那条空 `FunctionInfo`。
```

### `L1567` — `struct FunctionSlot`

```rust
/// 这个槽最后一次被写入的回合号（`None` = 开局以来还没进化过）。
```

### `L1576` — fn is_empty(&self) -> bool
- Scope: `impl FunctionSlot`

```rust
/// 开局状态：空函数、没被算过（`docs/98` §3.1 的 tick=15 那批空 `FunctionInfo`）。
```

### `L1582` — struct SoldierFunctions

```rust
/// `soldier_id → 函数槽`。**一士兵一格**，同一玩家的不同士兵互不影响（`docs/98` §3.3）。
```

### `L1593–L1595` — fn register(&mut self, soldier_id: i64) -> &mut FunctionSlot
- Scope: `impl SoldierFunctions`

```rust
/// 登记一个士兵的**空**槽（开局每个士兵各一条空 `FunctionInfo`）。
///
/// 已存在时**不覆盖**（重复登记不是"把这格清空"）。
```

### `L1600` — fn slot(&self, soldier_id: i64) -> Option<&FunctionSlot>
- Scope: `impl SoldierFunctions`

```rust
/// 这个士兵的槽（没登记过 = `None`）。
```

### `L1605` — fn tokens(&self, soldier_id: i64) -> Option<&[Token]>
- Scope: `impl SoldierFunctions`

```rust
/// 这个士兵当前的函数。
```

### `L1610–L1612` — fn set(&mut self, soldier_id: i64, tokens: Vec<Token>, turn: u64) -> &mut FunctionSlot
- Scope: `impl SoldierFunctions`

```rust
/// 写回一个士兵的函数（`0x3f27d0` 的 Rust 形态）。**覆盖**，不是追加。
///
/// 没登记过的士兵会被顺手建格（真实链路里槽是开局建的，这里只是不 panic）。
```

### `L1620` — fn updated_turn(&self, soldier_id: i64) -> Option<u64>
- Scope: `impl SoldierFunctions`

```rust
/// 这个士兵被算过的回合号。
```

### `L1625` — fn len(&self) -> usize
- Scope: `impl SoldierFunctions`

```rust
/// 已登记的士兵数。
```

### `L1634` — fn soldier_ids(&self) -> impl Iterator<Item = i64> + '_
- Scope: `impl SoldierFunctions`

```rust
/// 已登记的士兵 id（`BTreeMap` ⇒ 顺序确定）。
```

### `L1640–L1643` — struct SoldierTurn

```rust
/// 一个士兵"这一回合"的进化结果。
///
/// `tokens` 已经写进 [`SoldierFunctions`] 里该士兵的槽；`survivors` 是这一代留下的
/// 存活者，交给调用方更新该士兵的胜者、种群和穿障碍标志。
```

### `L1647` — `struct SoldierTurn`

```rust
/// 这是该士兵第几回合被轮到时算的（写入 [`FunctionSlot::updated_turn`]）。
```

### `L1649` — `struct SoldierTurn`

```rust
/// 本回合该士兵要发的函数（写进 `FunctionInfo{soldier_id}` 的那条）。
```

### `L1651` — `struct SoldierTurn`

```rust
/// 进化后的存活者，按分数降序（`evolve_with_budget` 的返回）。
```

### `L1655–L1672` — struct SoldierEvolver<'a>

```rust
/// "为一个士兵进化一次"的入口。
///
/// 为独立对局工具绑定普通或微分方程搜索所需的上下文。
/// 评分上下文由"本回合这个射手"的位置/朝向决定（`flip` 来自队伍，`docs/105`），
/// 参数与预算来自难度档（`docs/93`），结果写进这个士兵自己的槽。
///
/// ```text
/// // 典型调用顺序（`graphwar_turn_manager.rs` 先定射手，AI 只为它跑）：
/// let d = turns.begin_turn(player_id, |id| life_state(id), timed_out);
/// if let TurnDecision::Announce { soldier_id, flip, .. } = d {
///     if soldier_id != 0 {
///         let ctx = ScoringContext { x0, y0, flip, step: SERVER_STEP, mask, targets, limit };
///         let ev = SoldierEvolver::new(params(level), VarMode::Normal, ctx)
///             .with_budget(Some(GAME_TIME_BUDGET_SECS));
///         let out = ev.evolve_soldier(&mut slots, soldier_id, turn_no, pop, &mut next);
///     }
/// }
/// ```
```

### `L1674` — `struct SoldierEvolver<'a>`

```rust
/// 难度参数（`params(level)`）。
```

### `L1676` — `struct SoldierEvolver<'a>`

```rust
/// 变量模式（`Normal` / `DiffEq`，见 `docs/94`）。
```

### `L1678` — `struct SoldierEvolver<'a>`

```rust
/// 这一回合的评分上下文（射手的 `x0/y0/flip` + 掩膜 + 目标）。
```

### `L1680` — `struct SoldierEvolver<'a>`

```rust
/// 墙钟预算：`Some(25.0)` = 真游戏（`docs/93`）；`None` = 不限时（测试用）。
```

### `L1682` — `struct SoldierEvolver<'a>`

```rust
/// 由上一轮同一士兵的得分和文本决定。首次出手为 false。
```

### `L1691` — fn with_budget(mut self, secs: Option<f64>) -> Self
- Scope: `impl <'a> SoldierEvolver<'a>`

```rust
/// 设墙钟预算。真游戏用 `Some(GAME_TIME_BUDGET_SECS)`；测试传 `None` 保证可复现。
```

### `L1697` — fn seed_population(&self, next: &mut dyn FnMut() -> u64) -> Vec<Individual>
- Scope: `impl <'a> SoldierEvolver<'a>`

```rust
/// 生成实验用的外部输入。对局中开局传空向量。
```

### `L1702–L1709` — fn evolve_soldier(
- Scope: `impl <'a> SoldierEvolver<'a>`

```rust
/// 为**一个** `soldier_id` 跑一次进化，并把结果写进**它自己的**槽。
///
/// * 不选射手：`soldier_id` 必须由回合系统先给出（`docs/98` §0）；
/// * 不共享：同一玩家的另一个士兵的槽**完全不动**；
/// * 每回合重算：同一士兵第二次调用会**覆盖**上一次的 `tokens`，`updated_turn` 前进。
///
/// 普通模式开局 `pop` 为空，每个槽独立生成随机父代。
/// 微分方程模式从当前士兵的函数开始，已有空函数和查无此人是两种输入。
```

### `L1745–L1774`

```rust
// ---------------------------------------------------------------------------
// 评分排序的比较器（原版 `graphwar_function_evolutionator.rs:169:94` / `:273:90`）
// ---------------------------------------------------------------------------
//
// 本模块的 12 个「匿名单态化」函数（`fixtures/function_coverage.tsv` 里
// graphwar_function_evolutionator.rs 那批 F3 noname）**不是本模块的函数体**，
// 而是 **std `core::slice::sort` 的单态化**：元素步长 + 三段自递归 + 归并/搬移，
// 本模块的代码只是被**内联进去的比较器**。证据（`tools/addr_probe.py dis`，
// 逐块见 `fixtures/f3_heavy_anchors.tsv`）：
//
// * 6 个函数尺寸成对出现（FDE 尺寸逐对相同），两条的 `panic::Location` 分别是本文件
//   **`:169:94`** 与 **`:273:90`** ⇒ 同一批 std 内核 × 两个比较器站点；
// * 比较器本体是「元素 **+0x18** 处的 f64 做 `ucomisd`，`jp` 命中就 panic」
//   ⇒ `partial_cmp().unwrap()`（`None` = 有 NaN ⇒ 立刻 panic，**没有**退化成某个默认序）；
// * 调用侧交叉证据：`169:94` 那一族只被变体 A `calculate_functions` 调用、
//   `273:90` 那一族只被变体 B `calculate_functions_old` 调用。
//
// ⚠️ **本注刻意不写那 12 个 vaddr**：`tools/function_coverage.py` 的 P2 判据是
// 「地址出现在注释里且能贴到一个 fn 上 ⇒ 有实现」，把 std 内核的地址写在这个比较器的
// doc 里会被机判成"那 12 条有实现了"——本轮实测过，确实会假抬 5 条 F1（T71 已回退）。
// 逐条地址见 `fixtures/f3_heavy_anchors.tsv`（那份表不是 fn 的 doc，不进机判）。
//
// ⇒ 源码层能落的**只有比较器**；排序本体是标准库的（`slice::sort_by`），
// **不重写**（重写 std 的排序等于凭空造一份没有物证的实现）。
//
// ⚠️ 档位：**观测**（比较器形状 + NaN ⇒ panic + 两个 Location + 调用侧配对）。
// ⚠️ **推断**：①两处（169 / 273）在机器码层面**看不出差别** ⇒ 是否同一个源码比较器**未证**
// （缺：两处闭包/函数的捕获集合差异）；②排序方向（升序）是**推断** —— 依据是
// `partial_cmp(a,b)` 配 `sort_by` 的自然写法，缺的证据是能区分 `cmp(a,b)` 与 `cmp(b,a)`
// 的寄存器序（`ucomisd` 的操作数序在被内联的版本里被优化掉了）。
```

### `L1776–L1779` — fn score_ordering(a: f64, b: f64) -> core::cmp::Ordering

```rust
/// 原版 `graphwar_function_evolutionator.rs:169:94` / `:273:90` 的评分比较器。
///
/// 语义：按两个评分（f64）的**全序**比较；**任何一个是 NaN ⇒ panic**
/// （原版就是 `.unwrap()`：`ucomisd` 后紧跟 `jp → panic`，见上）。
```

### `L1781–L1784` — `fn score_ordering(a: f64, b: f64) -> core::cmp::Ordering`

```rust
// 反汇编形状：`ucomisd` + `jp <panic>`（NaN 就炸），其余走 `cmpltsd`/`xorpd` 合成
// `Less/Greater/Equal` —— 与 `f64::partial_cmp` 的内联结果一致。
// 原版就是 `.unwrap()`（`Option::unwrap` 的 panic 消息逐位一致）⇒ 这里也用 `.unwrap()`，
// **不**换成带自定义消息的 `expect`（那会改掉 panic 文本）。
```

### `L1788–L1790` — fn sort_scores(scores: &mut [f64])

```rust
/// 按 [`score_ordering`] 升序排一组评分（= 原版那两处 `sort_by` 的比较器用法）。
///
/// 只在**没有 NaN** 时成立；有 NaN 时和原版一样 panic。
```

### `L1795–L1797`

```rust
// ---------------------------------------------------------------------------
// 适应度（docs/74 的公式，接上路径采样与命中判定）
// ---------------------------------------------------------------------------
```

### `L1799–L1812` — struct ScoringContext<'a>

```rust
/// 一次评分的上下文。
///
/// 离线分析输入，尚无原版同型结构的证据。原版调用 [`GraphwarFunctionEvolutionator::score_function`]
/// 时 `rdi`=sret、`rsi`=进化器、`rdx`=函数引用、`ecx`=射手 id、`xmm0`=step
/// （`0x51bc7a`–`0x51bc93`）。下表中 `ctx` 指进化器。
///
/// | 我方字段 | 真值里的来源 |
/// |---|---|
/// | `x0`/`y0`/`flip` | `ctx+0x18` 之后那份"开火上下文"（`0x51a98e` 把 step 写进 `ctx+0x18`） |
/// | `step` | 参数 `xmm0`（`0x51a761` 存进 `[rsp+0x78]`） |
/// | `mask`/`targets` | 同上那份开火上下文（弹道与命中由 `0x3c2bc0` 算） |
/// | `limit` | `ctx+0x58`（`0x51b0f8 mov ecx,[rcx+0x58]`） |
/// | `shooter_id` | 参数 `ecx`（`0x51a767` 存进 `[rsp+0x28]`，`0x51a9e4` 交给射手表查表） |
/// | `teams` | `[ctx+8]` 的队伍表（`0x51aa06` / `0x51ac21` 查表），`[ctx+0]` 为函数表 |
```

### `L1817` — `struct ScoringContext<'a>`

```rust
/// 采样步长：粗评 `0.5`、精评 `0.01`（`docs/74` §1.1 的 `X`）。
```

### `L1819` — `struct ScoringContext<'a>`

```rust
/// 障碍掩膜（只含障碍）。
```

### `L1821` — `struct ScoringContext<'a>`

```rust
/// 目标士兵（**不含射手本人**）。
```

### `L1823` — `struct ScoringContext<'a>`

```rust
/// 复杂度硬上限（`V > limit` 罚 5e7）。
```

### `L1825–L1826` — `struct ScoringContext<'a>`

```rust
/// 射手 id = 评分核心的第 4 个参数 `ecx`。
///
```

### `L1828–L1829` — `struct ScoringContext<'a>`

```rust
/// 实体 id → 队伍。原版进化器 `+0x08` 的队伍表和配置 `+0x30` 共用同一份数据。
/// `+0x00` 是本次评分的函数表，射手和目标都在队伍表里查。
```

### `L1834–L1837` — fn with_step(&self, step: f64) -> ScoringContext<'a>
- Scope: `impl <'a> ScoringContext<'a>`

```rust
/// 同一上下文换个采样步长。
///
/// 两阶段评分**只差这一个字段**（反汇编里就是评分核心第 1 个 SSE 参数
/// `xmm0`：粗评 0.5、精评 0.01），所以换步长不需要重建上下文。
```

### `L1852–L1855` — fn evaluate_mode(&self, tokens: &[Token], mode: VarMode, phase: Phase) -> Evaluation
- Scope: `impl <'a> ScoringContext<'a>`

```rust
/// 按指定模式与阶段评分：`Phase::Coarse` → 0.5、`Phase::Fine` → 0.01。
///
/// - `VarMode::Normal`：先插入修正常数（`[Add, ..source, Const(offset)]`）再评分，`V = source_len + 2`；
/// - `VarMode::DiffEq`：不插修正常数、走 ODE 路径，`V = source_len`。
```

### `L1861–L1863` — fn evaluate(&self, tokens: &[Token], phase: Phase) -> Evaluation
- Scope: `impl <'a> ScoringContext<'a>`

```rust
/// 按阶段评分（Normal 模式）：`Phase::Coarse` → 0.5、`Phase::Fine` → 0.01。
///
/// 直接当两阶段评分器用：`|tokens, phase| ctx.evaluate(tokens, phase)`。
```

### `L1869–L1871` — fn fitness(tokens: &[Token], ctx: &ScoringContext) -> f64

```rust
/// 适应度：`2e6·(敌人 − 自己人) − dist − V²/100 − (V > limit ? 5e7 : 0)`。
///
/// 评分中的距离来自未命中的敌对目标。命中项只增减净命中数。
```

### `L1876–L1899` — fn score_from_terms(

```rust
/// `0x51a750` 的成绩汇总。命中与距离来自互斥结果，不能从命中点
/// 反算距离。夹具 `evolutionator_truth.jsonl` 直接穿过原版结算和评分两层。
/// 评分核心的**尾段**（`0x51b063`–`0x51b108`）：把已经汇总好的五项折算成 sret 的
/// `{score, hits}`。**这是分数算术的唯一一份实现** —— `fitness_eval` 与
/// `_scaffold::ai_explain::evaluate` 都调它（`docs/06-verification.md` (6-128.6) 的 C07 收口）。
///
/// 逐条对应的指令（`docs/06-verification.md` (6-128.2) 有完整清单）：
///
/// ```text
/// 51b063  test r13d,r13d / 51b066 mov eax,1 / 51b06b cmovle eax,r13d   ; eax = net<=0 ? net : 1
/// 51b06f  mov esi,[rsp+0x34] / 51b073 test esi,esi / 51b075 cmove eax,r13d  ; esi==0 ⇒ eax = net
/// 51b079  movsd 100.0 / 51b08f mulsd step / 51b098 cvtsi2sd esi
/// 51b09d  mulsd / 51b0a1 subsd xmm2,xmm1                               ; acc = −(esi·step·100)
/// 51b0ad  cvtsi2sd eax / 51b0b1 mulsd 2e6 / 51b0b9 addsd                ; score = eax·2e6 + acc
/// 51b0d9  subsd xmm1,[rsp+8]                                            ; − dist
/// 51b0bd  imul rcx,rdx（V·V）/ 51b0eb divsd 100.0 / 51b0ef subsd         ; − V²/100
/// 51b0f8  mov ecx,[rcx+0x58] / 51b0fb cmp / 51b0fe jbe / 51b100 addsd    ; V>limit ⇒ +(−5e7)
/// 51b111  mov [rcx+0x10],eax                                            ; hits（0xFFFFFFFF = −1）
/// ```
///
/// * `net` = 带符号命中数（异队 `+1` / 同队 `−1`）；
/// * `dist` = 距离项（初值 [`DIST_SENTINEL`]）；
/// * `esi` = `0x51acc8` 累加的穿障点数。它非零且净命中为正时，命中数
///   夹成 1，再扣 `esi × (step × 100)`。其余情况保留原净命中。
```

### `L1925–L1929` — fn prepare_score_function(

```rust
/// 按函数模式为评分核心准备临时 token 序列（与原版全部 8 处直接调用点逐位一致）：
///
/// - `VarMode::Normal`：头部插入 `Add`、尾部追加 `Const(y0 - eval(tokens, ±x0, 0, 0))`，
///   临时序列长度为 `source_len + 2`；调用方写回种群时保留未修正序列。
/// - `VarMode::DiffEq`：原样拷贝未修正序列，长度为 `source_len`。
```

### `L1945` — fn prepare_score_tokens(

```rust
/// 分析接口需要检查临时前缀序列，取走所有权。
```

### `L1955–L1959` — fn score_prepared_tokens(tokens: &[Token], mode: VarMode, ctx: &ScoringContext) -> Evaluat...

```rust
/// 对**已准备好的** token 序列直接评分（不附加修正常数），`V = tokens.len()`。
///
/// 对应原版底层评分核心语义：复杂度惩罚 `-V²/100` 与超限判定 `V > ctx.limit`
/// 均直接读取入参 token 向量长度。对未修正的候选函数评分应先经
/// [`prepare_score_tokens`]，或直接调用 [`fitness_eval`] / [`fitness_eval_mode`]。
```

### `L1966–L1968` — fn fitness_eval_mode(tokens: &[Token], mode: VarMode, ctx: &ScoringContext) -> Evaluation

```rust
/// 按指定模式评估未修正的候选函数：
/// - `VarMode::Normal`：先通过 [`prepare_score_tokens`] 插入偏移（`V = source_len + 2`）再评分；
/// - `VarMode::DiffEq`：跳过偏移插入（`V = source_len`），按 ODE 路径评分。
```

### `L1975` — fn fitness_eval(tokens: &[Token], ctx: &ScoringContext) -> Evaluation

```rust
/// Normal 模式候选函数评分：先插入修正常数再送入评分核心（`V = source_len + 2`）。
```

### `L1985–L1986` — fn create_random_function_matches_tokens_and_continuous_word_cursor()
- Scope: `mod tests`

```rust
/// Windows RVA 0x307e0 与 ELF / Mach-O 各阶段逐次对照。
/// 保留两次调用间未使用的高半字，单独比较每次生成结束的字游标。
```

### `L2019–L2027` — const REAL_KEY1: &str =
- Scope: `mod tests`

```rust
/// `fixtures/ai_gen_parity.tsv` 里的 32 字节 key（十六进制）。
// ===================================================================
// T59 真值（**unicorn 直调真二进制** —— 不是我方实现的输出）
// ===================================================================
// 生成：`.reference/venv/bin/python tools/gen_test_expectations2.py`
//        → `fixtures/test_expectation_truth2.tsv` 的 `E/*` 段（`--check` 只比对不写）。
// 手段：`tools/ai_gen_parity.py::run_binary` —— 把 ChaCha key 写进 `state+0x120`，再直接调
//   `random_function 0x4ef020` / `mutate 0x4ee720` / `assemble 0x4ee0e0`，逐 token 读 `Vec<Token>`。
// key = `key_of(1)` = `(j*11 + 37) & 0xFF`（j = 0..31），与我方 `ChaCha12::from_seed` 同一条流。
```

### `L2030–L2033` — const REAL_TAG_HIST: [(u64, usize); 15] = [
- Scope: `mod tests`

```rust
/// 真二进制 `mode=0`（Normal）**1200 次** `random_function` 的 tag 直方图（共 **11351** token）。
/// tag 见 `crate::Function`：0=VarX / 3=Add / 4=Sub / 6=Mul / 7=Divide / 8=Pow / 9=Sqrt /
/// 10=Log / 11=Ln / 12=Exp / 13=Abs / 14=Sin / 15=Cos / 16=Tan / 17=Const。
/// **没有** 1(VarY)/2(VarDy)/5(UnaryMinus)/18,19(括号) ⇒ "Normal 不产 y/负号"是真机行为。
```

### `L2038` — const REAL_GEN_LEN: (f64, f64, usize, usize) = (9.4592, 10.0097, 0, 24)
- Scope: `mod tests`

```rust
/// 真二进制 1200 次生成的输出长度：均值 9.4592（含 0 长度）/ 非零均值 10.0097 / 范围 [0,24]。
```

### `L2040–L2042` — const REAL_MUTATE_VARY: [(u64, u64); 3] =
- Scope: `mod tests`

```rust
/// 真二进制 `mutate`（`0x4ee720`，key=REAL_KEY1）的**逐 token 真值**：
/// `[VarY] → [Add, Const(0x403b458e13264d43), VarY]`、`[VarX] → [Add, Const(同一位型), VarX]`、
/// `[Add,Sin] → 原样两枚`（没有值 token 时不动）。
```

### `L2048` — const REAL_MUTATE_CONST_200: usize = 200
- Scope: `mod tests`

```rust
/// 真二进制 `mutate(Const(3.0))`：**200 个不同 key 全部改变了值**；前三个输出位型如下。
```

### `L2052–L2054` — const REAL_ASSEMBLE_FILL: u64 = 0
- Scope: `mod tests`

```rust
/// 真二进制 `assemble`（`0x4ee0e0`，key=REAL_KEY1）的**逐 token 真值**：
/// `[VarX] → [VarX]`（已定稿不动）；`[Add,VarX] → [Add,VarX,VarX]`（补 VarX）；
/// `[Add,Const(3)] → [Add,Const(3),VarX]`；`[Sin,VarX,Add] → [Sin,VarX]`（**丢掉悬空算子**）。
```

### `L2055` — inline: `const REAL_ASSEMBLE_FILL: u64 = 0;`

```rust
// 填充 token = VarX
```

### `L2056` — `mod tests`

```rust
/// 真二进制 60 次生成再喂 assemble：**32 次变长**、2 次同长、26 次变短 ⇒ 裸生成器确实不补齐。
```

### `L2058` — fn real_mutate(input: &[(u64, u64)]) -> Vec<Token>
- Scope: `mod tests`

```rust
/// 用真值的 key 跑一次 `mutate`（`0x4ee720` 的入口 `mutate_w`）。
```

### `L2082` — fn fn_of_tag(tag: u64) -> Function
- Scope: `mod tests`

```rust
/// 夹具里的 tag 整数 → `Function`（判别值与二进制的 tag word 一致，见 `src/lib.rs`）。
```

### `L2107` — fn to_tokens(v: &[(u64, u64)]) -> Vec<Token>
- Scope: `mod tests`

```rust
/// 夹具里的 `(tag, value_bits)` → `Token`。
```

### `L2114` — fn parse_tokens(s: &str) -> Vec<(u64, u64)>
- Scope: `mod tests`

```rust
/// 夹具里的 token 串：`tag:value_bits` 逗号分隔（`value_bits` = f64 的位型，十六进制）。
```

### `L2145` — `mod tests > fn weights_sum_to_85()`

```rust
// DiffEq 下变量权重拆成 x=6 / y=4（实测 6.83% / 4.86%，docs/71 §5.1）
```

### `L2150–L2151` — `mod tests > fn weights_sum_to_85()`

```rust
// ---- T59 真值：权重表不是"我方自己写着 85"——真二进制 1200 次生成的 tag 直方图折成
// 85 分母后**恰好**加起来是 85.000，而且**恰好 15 个 tag**（与 Normal 表的 15 个区间同数）。
```

### `L2164–L2165` — fn distribution_matches_table()
- Scope: `mod tests`

```rust
/// T59 真值：这段期望值不再由"我方 RNG 抽样 vs 我方权重表"给，而是
/// **真二进制 1200 次 `random_function` 的 tag 直方图**（11351 token）对 `table()` 的比例检验。
```

### `L2169` — inline: `const N: u32 = 170_000;`

```rust
// 2000 轮 × 85
```

### `L2178` — `mod tests > fn distribution_matches_table()`

```rust
// 34 次抽样里单点标准差约 sqrt(N·p·(1-p))，这里放宽到 5%
```

### `L2185` — `mod tests > fn distribution_matches_table()`

```rust
// ---- T59 真值：真二进制直方图 vs 权重表的比例（每 tag 允差 5σ + 40，σ=sqrt(N·p·(1-p))）----
```

### `L2219–L2221` — `mod tests > fn constants_are_normal_scaled_by_10_2()`

```rust
// T59 真值：真二进制 11351 个 token 里有 1503 个 Const（13.24%）——与权重表
// 11.255/85 = 13.24% 一致。N(0,10.2) 的**尺度**这一条仍只有 docs/71 §5.1 的实测背书
// （真值表未存 const 值的统计），登记为"部分换真值"。
```

### `L2234` — `mod tests > fn never_emits_y_or_neg()`

```rust
// 分派表里没有 VarY / VarDy / UnaryMinus / 括号，NORMAL 模式不应出现
```

### `L2247–L2248` — `mod tests > fn never_emits_y_or_neg()`

```rust
// ---- T59 真值：真二进制 mode=0 的 11351 个 token 里**一次**都没有
// VarY(1)/VarDy(2)/UnaryMinus(5)/括号(18,19) ----
```

### `L2263` — `mod tests > fn mutate_does_nothing_without_value_tokens()`

```rust
// T59 真值：真二进制 mutate([Add,Sin]) 原样返回两枚（`0x4ee720`，key=REAL_KEY1）
```

### `L2281` — `mod tests > fn mutate_wraps_y_like_x()`

```rust
// ---- T59 真值：真二进制 mutate([VarY]) 的逐 token 结果（含常数的 f64 位型）----
```

### `L2282` — inline: `let real = real_mutate(&[(1, 0)]);`

```rust
// 真二进制的输入 = [VarY]
```

### `L2284` — `mod tests > fn mutate_wraps_y_like_x()`

```rust
// 我方用**同一个 key** 必须逐位复现真二进制
```

### `L2296–L2297` — `mod tests > fn mutate_constant_is_multiplicative_drift_or_refresh()`

```rust
// 反复变异同一个常数：结果必须是"乘上 (1+N)"或"换成新的 N(0,10.2)"之一，
// 所以绝不能保持原值不变。
```

### `L2308` — `mod tests > fn mutate_constant_is_multiplicative_drift_or_refresh()`

```rust
// T59 真值：真二进制 mutate(Const(3.0)) 在 200 个不同 key 下 200/200 都改变了值
```

### `L2313` — `mod tests > fn mutate_constant_is_multiplicative_drift_or_refresh()`

```rust
// 我方同 key 复现（真值表第一个样本的 key 就是 REAL_KEY1 那一条流的首笔）
```

### `L2324` — `mod tests > fn mutate_spreads_constants_over_many_rounds()`

```rust
// 乘性随机游走：多轮之后常数会明显偏离初值（这正是 1770417.48 的成因）
```

### `L2338` — `mod tests > fn mutate_spreads_constants_over_many_rounds()`

```rust
// T59 真值：真二进制 mutate(Const) 的三个样本值都不是原值，且都是有限数
```

### `L2359` — `mod tests > fn mutate_wraps_x_in_an_operation()`

```rust
// ---- T59 真值：真二进制 mutate([VarX]) 的逐 token 结果，常数位型与 [VarY] 相同 ----
```

### `L2360` — inline: `let real = real_mutate(&[(0, 0)]);`

```rust
// 真二进制的输入 = [VarX]
```

### `L2370–L2372` — `mod tests > fn mutation_only_grows_or_keeps_the_sequence()`

```rust
// 注意：y 分支插入常数后会短暂出现"两个值相邻"的形态，
// 这在前缀式里是不合法的 —— 说明调用方后面应该还有一趟修复
// （GW1 里对应 adjustFunction）。这里只断言"不会越变越短、不会 panic"。
```

### `L2387` — `mod tests > fn mutation_only_grows_or_keeps_the_sequence()`

```rust
// T59 真值：真二进制 mutate 的三类输入长度都不减：([VarX]→3)、([Const]→1)、([Add,Sin]→2)
```

### `L2409` — `mod tests > fn random_length_is_normal_10_5()`

```rust
// cvttsd2si 向零截断，连续分布截断后均值系统性下移约 0.5
```

### `L2414–L2415` — `mod tests > fn random_length_is_normal_10_5()`

```rust
// ---- T59 真值：真二进制 1200 次生成的输出长度均值 9.4592（含 0）/ 非零均值 10.0097 /
// 范围 [0,24] ⇒ "截断后的均值 ≈ 9.5" 是真机数字，不是我方 RNG 自己说了算 ----
```

### `L2421–L2424` — fn mutations_keep_the_sequence_well_formed()
- Scope: `mod tests`

```rust
/// T59：**换不了**（如实登记）。真二进制 `assemble` 会把悬空的二元算子**丢掉**
/// （`[Sin,VarX,Add] → [Sin,VarX]`，见 `repair_fixes_arbitrary_sequences` 的真值用例），
/// 说明原版对"合法"的判据不是本函数的前缀式计数；我方 `is_well_formed` 前缀判据没有对应的
/// 二进制函数，所以这一条仍是**契约断言**（自洽判据），不当成复原证据。
```

### `L2427–L2429` — fn well_formed(tokens: &[Token]) -> bool
- Scope: `mod tests > fn mutations_keep_the_sequence_well_formed()`

```rust
// y 与 x 统一走"包一层"之后，反复变异应始终保持合法前缀式。
// 判定方式：从左到右走一遍，needed 从 1 开始，
// 叶子 -1、算子 +(arity-1)，走完必须恰好为 0。
```

### `L2440` — inline: `_ => {}`

```rust
// 一元算子：arity 1 → +0
```

### `L2462–L2464` — fn repair_fixes_arbitrary_sequences()
- Scope: `mod tests`

```rust
/// T59 真值：真二进制 `assemble`（`0x4ee0e0`）对四类输入的逐 token 输出 ——
/// `[VarX]→[VarX]`、`[Add,VarX]→[Add,VarX,VarX]`、`[Add,Const3]→[Add,Const3,VarX]`、
/// `[Sin,VarX,Add]→[Sin,VarX]`（**变短**：悬空算子被丢掉）。填充 token 是 **VarX**。
```

### `L2482` — `mod tests > fn repair_fixes_arbitrary_sequences()`

```rust
// ---- T59 真值：真二进制 assemble 的四个逐 token 用例 ----
```

### `L2492` — `mod tests > fn repair_fixes_arbitrary_sequences()`

```rust
// [VarX] 已定稿：原样
```

### `L2494` — `mod tests > fn repair_fixes_arbitrary_sequences()`

```rust
// [Add,VarX] 缺一个操作数 ⇒ 补 VarX
```

### `L2496` — `mod tests > fn repair_fixes_arbitrary_sequences()`

```rust
// [Add,Const3] ⇒ 补 VarX
```

### `L2501` — `mod tests > fn repair_fixes_arbitrary_sequences()`

```rust
// [Sin,VarX,Add] 尾部多一个二元算子 ⇒ 丢掉，长度 3 → 2
```

### `L2507–L2508` — `mod tests > fn random_individual_is_always_well_formed()`

```rust
// “造一个随机个体” = 生成（`0x4ef020`）+ 装配（`0x4ee0e0`）两步，
// 所以**成对**调用之后一定合法（`docs/06-verification.md` (6-73.5) 第 5 条）。
```

### `L2515–L2516` — `mod tests > fn random_individual_is_always_well_formed()`

```rust
// T59 真值：真二进制**裸生成**的输出常常还残缺 —— 120 例里 **109 例**再喂 `assemble`
// 会发生变化（空样本另有 66/1200）。所以"生成 + 装配"两步才是一个合法个体，与我方分层一致。
```

### `L2523–L2526` — `mod tests > fn raw_generator_does_not_assemble()`

```rust
// 裸生成器（`0x4ef020`）**不补齐**：`0x4ef0bf test %ebx,%ebx` / `0x4ef0c1 jle`
// 对 `n <= 0` 直接返回空 Vec，抽出来的 token 流也可能残缺——
// 补齐是调用方（工厂 / 随机新生 / 精评换新）单独一步。
// 判据：500 次里至少有 1 次裸产出不合法（否则这条“分层”就没有可观测后果）。
```

### `L2536–L2538` — `mod tests > fn raw_generator_does_not_assemble()`

```rust
// T59 真值：真二进制 120 次"生成 → 再喂 assemble"：**55 次变长**、4 次同长、**61 次变短**
// （变短 = 丢掉悬空算子）⇒ 裸生成器的输出确实不是定稿，分层是真的。
// 复算：tools/gen_test_expectations2.py 的 E15 段（`gen_vs_assemble_120`）。
```

### `L2542` — `mod tests > fn raw_generator_does_not_assemble()`

```rust
// 我方用同一把 key 复现"gen 的输出不是定稿"这件事：至少有一例在被 assemble 后变化
```

### `L2553` — `mod tests > fn raw_generator_does_not_assemble()`

```rust
// 装配之后必须是一个合法个体（契约；真值侧的 109/120 说明"装配前后会变"这件事是真的）
```

### `L2558–L2571` — fn token_stream_matches_the_binary_for_an_injected_key()
- Scope: `mod tests`

```rust
// -----------------------------------------------------------------------
// C3：同 key ⇒ 与真二进制的 token 流**逐 token 相同**（`docs/06-verification.md` (6-77)）
// -----------------------------------------------------------------------
//
// 真值夹具 `fixtures/ai_gen_parity.tsv` 由 `tools/ai_gen_parity.py` 生成：
// 它把 ChaCha key 注入真二进制（`state+0x120`），再直接 unicorn 调用
// `random_function 0x4ef020` / `assemble 0x4ee0e0` / `mutate 0x4ee720` /
// `factory 0x4ee3a0`，把产出的 `Vec<Token>` 逐 token 记下来。
//
// 判据（`fixtures/ai_src_fix_plan.txt` 的 P2，**改代码之前就写死**）：
// * `tag` 必须逐个相同；
// * `tag == Const(17)` 的 token 还要 `f64::to_bits()` 相同；
// * 非 const token 的 `value` 字段在二进制里是**上一枚常量的残值**（生成时根本不写它），
//   所以只登记、不比。
```

### `L2576` — inline: `let mut with_fill = 0usize;`

```rust
// 覆盖到“补齐”的行
```

### `L2647` — fn words_split_one_u64_into_two_words()
- Scope: `mod tests`

```rust
/// 字流：1 个字的抽样不能吞掉另一个字（这条是 #4 的地基）。
```

### `L2655` — inline: `assert_eq!(w.u64(), 0x99aabbcc_ddeeff00);`

```rust
// 跨 u64 边界的第二种情况
```

### `L2656–L2657` — `mod tests > fn words_split_one_u64_into_two_words()`

```rust
// 再取一个字：这一 u64 已经被 u64() 吃干净，会去问底层 —— 但底层没数了，
// 所以这里只验证前三条（不 panic 的路径已覆盖）。
```

### `L2670` — inline: `let p = params(1);`

```rust
// 种群 50 → 存活 s = 10，每个槽 1 克隆 + 4 工厂子代
```

### `L2677` — `mod tests > fn next_generation_keeps_size_and_reuses_head()`

```rust
// 记录评分调用顺序：每槽 = 1 个克隆 + 4 个工厂子代 ⇒ 第 5k 次就是第 k 个克隆。
```

### `L2684` — `mod tests > fn next_generation_keeps_size_and_reuses_head()`

```rust
// 改动后：返回值是**存活者** s = 种群/per_slot（二进制里截断后数组就只剩 s 个）
```

### `L2686` — `mod tests > fn next_generation_keeps_size_and_reuses_head()`

```rust
// 来自输入的前 10 个，故意逆序的旧分数不参与预排序。
```

### `L2690` — `mod tests > fn next_generation_keeps_size_and_reuses_head()`

```rust
// 克隆必须**重新粗评**（不是沿用父代分数）
```

### `L2707` — `mod tests > fn evolve_runs_requested_generations()`

```rust
// 结果应按分数降序
```

### `L2715–L2717` — `mod tests > fn evolve_can_learn_to_hit_a_target()`

```rust
// 端到端：射手在 (10,0)，敌人在 (0,0)，空场。
// 初始种群是随机函数，几乎不可能命中（分数约 -1e6）；
// 跑若干代后应当出现能命中的个体（分数 > 0）。
```

### `L2731–L2734` — `mod tests > fn evolve_can_learn_to_hit_a_target()`

```rust
// 射手记成队 0、靶子（id=1）不在表里 ⇒ 查不到 = `TEAM_UNKNOWN`。
// 真值的 `2` vs 已知队 走"敌人"分支（`0x51ae3f je 0x51ae5d`）；
// ⚠️ 别把这张表留空：`2` vs `2` 是**自己人**（`0x51ae31 je 0x51ae4c`），
// 全空 = 全场都是队友，命中反而 −2e6。
```

### `L2738` — `mod tests > fn evolve_can_learn_to_hit_a_target()`

```rust
// 现在每代只留 20% 存活者（s = 种群/5），所以种群要比以前大一些。
```

### `L2742` — `mod tests > fn evolve_can_learn_to_hit_a_target()`

```rust
// 两阶段：粗评 0.5、精评 0.01（后者只跑前 3 名）
```

### `L2754–L2756` — fn two_phase_constants_match_disassembly()
- Scope: `mod tests`

```rust
// -----------------------------------------------------------------------
// 两阶段评分（docs/97）
// -----------------------------------------------------------------------
```

### `L2760` — inline: `assert_eq!(COARSE_STEP, 0.5);`

```rust
// 0x19f6d0
```

### `L2761` — inline: `assert_eq!(FINE_STEP, 0.01);`

```rust
// 0x19f110
```

### `L2764` — inline: `assert_eq!(FINE_RANKS, 3);`

```rust
// 三段展开
```

### `L2765` — inline: `assert_eq!(CONSISTENCY_TOL, 0.5);`

```rust
// 与粗评步长复用同一常量
```

### `L2766` — inline: `assert_eq!(DIST_SENTINEL, 1_000_000.0);`

```rust
// 0x19fb30
```

### `L2769–L2771` — `mod tests`

```rust
// -----------------------------------------------------------------------
// 真值对拍：unicorn 直调评分核心 0x51a750（`docs/06-verification.md` (6-128)）
// -----------------------------------------------------------------------
```

### `L2773` — `mod tests`

```rust
// 17 组原始与修正后序列的三方对拍统一见 tests/ai_complexity_c03_truth.rs。
```

### `L2775–L2779` — fn score_from_terms_matches_the_scoring_core_on_synthetic_results()
- Scope: `mod tests`

```rust
/// `score_from_terms`（尾段 `0x51b063`–`0x51b108` 的唯一实现）对 22 条**合成结果项**
/// 的逐位对拍 —— 真值那一列是 unicorn 直调 `0x51a750` 的 sret，逐条不经过任何我方代码。
///
/// 这组用例覆盖了 `fitness_eval` 走不到的 `esi` 分支（`Y14`/`Y21`：`esi != 0` 时
/// 命中数被夹成 1，并扣 `−(esi·step·100)`），也覆盖了 `dist` 取 min 后的减法。
```

### `L2807` — fn friendly_fire_is_negative_and_hits_are_not_a_constant()
- Scope: `mod tests`

```rust
/// `0x51ae51`/`0x51ae62` 决定符号。只有未命中的敌人才贡献距离。
```

### `L2813` — `mod tests > fn friendly_fire_is_negative_and_hits_are_not_a_constant()`

```rust
// `0` 从 (0,0) 出发是一条 y=0 的水平线（x: 0→20，`examples/score_probe` 的点列）。
```

### `L2817` — `mod tests > fn friendly_fire_is_negative_and_hits_are_not_a_constant()`

```rust
// ① 敌人（队 1，射手队 0）：Normal 模式先偏移（V = 1 + 2 = 3）⇒ 2e6 − d − 3²/100
```

### `L2845` — `mod tests > fn friendly_fire_is_negative_and_hits_are_not_a_constant()`

```rust
// ② 自己人（队 0）：命中 ⇒ −2e6 − 1e6 − (source_len+2)²/100（距离项**不更新**）
```

### `L2859–L2864` — `mod tests > fn evaluation_layout_matches_the_sret_stub()`

```rust
// 评分核心 0x51a750 的四个写回点：
//   0x51b10d movsd [rcx]      (f64 score)
//   0x51b11d movsd [rcx+8]    (f64 dist)
//   0x51b111 mov   [rcx+0x10] (u32 hits)
//   0x51b114 mov   [rcx+0x14] (u32 esi)
// ⇒ 24 字节 / 4 字段。调用点 0x51bc93 之后只拷 24 字节出去（0x51bce5 + 0x51bcf4）。
```

### `L2874` — `mod tests > fn individual_layout_matches_the_48_byte_stride()`

```rust
// 0x51b440 里 `rcx = n*3*16 = n*48` 是个体步长；评分四元组抄到 +0x18/+0x20/+0x28。
```

### `L2886` — `mod tests > fn consistency_rule_matches_the_asm()`

```rust
// 1) 命中数不同 → 不一致（0x51c3c3 jne）
```

### `L2889` — `mod tests > fn consistency_rule_matches_the_asm()`

```rust
// 2) 命中数相同、|Δdist| <= 0.5 → 一致（0x51c3e4 jbe）
```

### `L2892` — `mod tests > fn consistency_rule_matches_the_asm()`

```rust
// 3) |Δdist| > 0.5 → 不一致
```

### `L2895` — `mod tests > fn consistency_rule_matches_the_asm()`

```rust
// 4) NaN 走 ucomisd 的 unordered ⇒ CF/ZF 置位 ⇒ jbe 成立 ⇒ 算"一致"
```

### `L2899–L2903` — fn fine_pass_replaces_individuals_when_hits_disagree()
- Scope: `mod tests`

```rust
/// 代末前 3 名精评：**粗评看不到、精评看得见的东西** 才会触发换新。
///
/// 场景：射手 (10,0) → 目标在原点，中间一堵很薄的竖墙（x≈1.25、厚 2 px = 0.1 单位）。
/// 粗评 step=0.5 的采样点落在 x=1.5 与 x=1.0 上、**跨过**这堵墙 ⇒ 以为能命中；
/// 精评 step=0.01 一定踩进墙里 ⇒ 知道打不到。这正是"精评纠偏"。
```

### `L2909` — `mod tests > fn fine_pass_replaces_individuals_when_hits_disagree()`

```rust
// 一点点试出墙的位置：要求粗评（0.5）的采样都躲开、精评（0.01）踩中
```

### `L2915` — `mod tests > fn fine_pass_replaces_individuals_when_hits_disagree()`

```rust
// 自检：粗评的两条采样点不在墙上，精评的一定会踩到
```

### `L2931–L2934` — `mod tests > fn fine_pass_replaces_individuals_when_hits_disagree()`

```rust
// 射手记成队 0、靶子（id=1）不在表里 ⇒ 查不到 = `TEAM_UNKNOWN`。
// 真值的 `2` vs 已知队 走"敌人"分支（`0x51ae3f je 0x51ae5d`）；
// ⚠️ 别把这张表留空：`2` vs `2` 是**自己人**（`0x51ae31 je 0x51ae4c`），
// 全空 = 全场都是队友，命中反而 −2e6。
```

### `L2938` — `mod tests > fn fine_pass_replaces_individuals_when_hits_disagree()`

```rust
// 一条"直着打过去"的函数：y = 0（前缀式只有一个常数 token）
```

### `L2946` — `mod tests > fn fine_pass_replaces_individuals_when_hits_disagree()`

```rust
// 让这条函数成为第一名，其余个体都是"很差"的函数
```

### `L2948` — inline: `p.population = 5;`

```rust
// s = 1：只有一个槽，正好第 0 名
```

### `L2960` — `mod tests > fn fine_pass_replaces_individuals_when_hits_disagree()`

```rust
// 分数**不写回**：仍是粗评（旧）值（反汇编 0x51c480 只覆盖 Vec）
```

### `L2969` — `mod tests > fn fine_pass_keeps_individual_when_consistent()`

```rust
// 空场：粗评、精评都说命中 ⇒ 一致 ⇒ 什么都不换
```

### `L2980–L2983` — `mod tests > fn fine_pass_keeps_individual_when_consistent()`

```rust
// 射手记成队 0、靶子（id=1）不在表里 ⇒ 查不到 = `TEAM_UNKNOWN`。
// 真值的 `2` vs 已知队 走"敌人"分支（`0x51ae3f je 0x51ae5d`）；
// ⚠️ 别把这张表留空：`2` vs `2` 是**自己人**（`0x51ae31 je 0x51ae4c`），
// 全空 = 全场都是队友，命中反而 −2e6。
```

### `L3006–L3008` — `mod tests > fn each_generation_coarsely_scores_everyone_plus_three_fine()`

```rust
// 反汇编 `0x51bc8b`（克隆）/`0x51c0c1`（工厂子代）都在 0.5 上评分，
// 代末另有 3 次 0.01 精评 ⇒ 每代 (种群 + 3) 次。
// 这与 docs/67 的运行时实测"每回合 = 代数 × (种群 + 3)"一致。
```

### `L3013` — inline: `ind.score = i as f64;`

```rust
// 让排序确定：分数 = 下标
```

### `L3061` — `mod tests > fn repair_fills_with_the_documented_mix()`

```rust
// 空向量 ⇒ need=1，必须补 1 个 token；统计补齐 token 的类型比例
```

### `L3075` — `mod tests > fn repair_fills_with_the_documented_mix()`

```rust
// 反汇编：rand%50 <25 → 常数(50%)、<42 → x(34%)、否则 y(16%)
```

### `L3098` — `mod tests > fn time_budget_stops_early_without_changing_semantics()`

```rust
// 原版用严格大于。两次读数相同允许第一代，下一纳秒才停止。
```

### `L3116` — `mod tests > fn game_budget_constant_matches_disassembly()`

```rust
// 反汇编 0x51b7cf：cmp $0x19 ⇒ 25 秒
```

### `L3122–L3123` — `mod tests > fn rng_u32_consumes_one_word_per_draw()`

```rust
// 每 token 一次 u32 抽样（反汇编 0x4ef193）。这里验证：
// 连续 16 次 next_u32 恰好用掉一个 ChaCha 输出块，第 17 次触发换块。
```

### `L3133` — `mod tests > fn rng_u32_consumes_one_word_per_draw()`

```rust
// 同种子两次运行必须一致
```

### `L3141` — `mod tests > fn cross_from_yields_a_well_formed_function()`

```rust
// 工厂只有**一个**父代（docs/99 §2）：取一棵完整子树再补齐，必须仍然合法
```

### `L3152` — `mod tests > fn factory_children_share_the_slot_parent()`

```rust
// 每槽 1 克隆 + (per_slot-1) 个工厂子代，全部来自同一父代 pop[i] 的简化结果
```

### `L3164` — `mod tests > fn factory_children_share_the_slot_parent()`

```rust
// 截断到 s = 10/5 = 2
```

### `L3168–L3170` — `mod tests`

```rust
// -----------------------------------------------------------------------
// 按士兵的进化层（docs/98 §3）
// -----------------------------------------------------------------------
```

### `L3172–L3174` — fn empty_field_targets() -> Vec<crate::graphwar_shot_calculator::settle::Target>
- Scope: `mod tests`

```rust
/// 空场 + 无目标时，分数只由 `V²/100` 决定 ⇒ **token 最少的个体一定赢**
/// （同分时 `sort_by` 是稳定排序，克隆排在子代前面，所以克隆保住第 0 名）。
/// 于是"塞一条 1 token 的函数当种子"就能让存活者**确定**，测试不依赖 RNG。
```

### `L3179` — fn const_zero_pop() -> Vec<Individual>
- Scope: `mod tests`

```rust
/// 只有一条 `Const 0.0`（1 个 token）——空场下不可能被更短的打败。
```

### `L3184` — fn const_seven_pop() -> Vec<Individual>
- Scope: `mod tests`

```rust
/// 同上但常数不同：用来证明"两个槽各存各的"。
```

### `L3189–L3192` — fn empty_field_evolver<'a>(
- Scope: `mod tests`

```rust
/// 造一个针对"空场"的进化器（难度参数调小，跑得快）。
///
/// `flip` 显式给：真链路里它来自**队伍**（`docs/105`），这里只为把 `ScoringContext`
/// 填满，与本测试的断言无关。
```

### `L3205–L3208` — `mod tests > fn empty_field_evolver<'a>(`

```rust
// 射手记成队 0、靶子（id=1）不在表里 ⇒ 查不到 = `TEAM_UNKNOWN`。
// 真值的 `2` vs 已知队 走"敌人"分支（`0x51ae3f je 0x51ae5d`）；
// ⚠️ 别把这张表留空：`2` vs `2` 是**自己人**（`0x51ae31 je 0x51ae4c`），
// 全空 = 全场都是队友，命中反而 −2e6。
```

### `L3219` — fn slots_start_empty_for_every_soldier()
- Scope: `mod tests`

```rust
/// 开局：每个士兵一条**空**槽（`docs/98` §3.1 的 tick=15）。
```

### `L3234` — fn two_soldiers_of_one_player_have_separate_slots()
- Scope: `mod tests`

```rust
/// **不共享**：为士兵 A 进化，同一玩家的士兵 B 的槽一点不动（`docs/98` §3.3）。
```

### `L3246` — `mod tests > fn two_soldiers_of_one_player_have_separate_slots()`

```rust
// A 写进去了（空场下 1 token 的种子必赢，内容确定 = [Const 0.0]）
```

### `L3251` — `mod tests > fn two_soldiers_of_one_player_have_separate_slots()`

```rust
// B 一点没动 —— 这就是"不共享"
```

### `L3258` — `mod tests > fn two_soldiers_of_one_player_have_separate_slots()`

```rust
// 两个槽**各存各的**：同一个玩家、同一条链路，内容互不相同
```

### `L3262` — `mod tests > fn two_soldiers_of_one_player_have_separate_slots()`

```rust
// 再写回一次 A 也不会碰到 B
```

### `L3269–L3270` — fn same_soldier_is_recomputed_next_turn()
- Scope: `mod tests`

```rust
/// **每回合重算**：同一士兵下一回合再调用会**覆盖**上一次结果（`docs/98` §3.2：
/// tick 168 / 12269 / 26038 三次文本都不一样）。
```

### `L3280` — `mod tests > fn same_soldier_is_recomputed_next_turn()`

```rust
// 第 1 回合：种子是 [Const 0.0]
```

### `L3285` — `mod tests > fn same_soldier_is_recomputed_next_turn()`

```rust
// 第 2 回合：种子换成 [Const 7.0] ⇒ 槽被**覆盖**，不是"沿用上次的结果"
```

### `L3291` — `mod tests > fn same_soldier_is_recomputed_next_turn()`

```rust
// 上一回合的结果**没有**被缓存下来复用：槽里只有这一次的
```

### `L3295` — fn slot_holds_the_best_survivor()
- Scope: `mod tests`

```rust
/// 进化结果就是"存活者第 0 个"（`evolve` 返回按分数降序的存活者）。
```

### `L3310` — fn budget_is_wired_to_the_game_value()
- Scope: `mod tests`

```rust
/// 预算接的是真游戏那档（25 s，`docs/93`）。
```

### `L3320` — fn soldier_id_comes_from_the_caller_not_the_ai()
- Scope: `mod tests`

```rust
/// `soldier_id` 由**外部**给出，本层不选射手：传什么 id 就写谁的槽。
```

### `L3328` — `mod tests > fn soldier_id_comes_from_the_caller_not_the_ai()`

```rust
// 同一个进化器先后为三个不同士兵算，槽各自独立
```

### `L3338–L3340` — `mod tests`

```rust
// ===================================================================
// T71：评分比较器（期望值来自反汇编：NaN ⇒ panic、否则全序）
// ===================================================================
```

### `L3342` — fn score_ordering_matches_partial_cmp()
- Scope: `mod tests`

```rust
/// 非 NaN 输入：与 `f64::partial_cmp` 逐条相同（含 -0.0/+0.0、±inf）。
```

### `L3351` — `mod tests > fn score_ordering_matches_partial_cmp()`

```rust
// `-0.0 == 0.0` ⇒ Equal（partial_cmp 的口径，原版没有把 -0.0 单独处理）
```

### `L3355` — fn score_ordering_panics_on_nan()
- Scope: `mod tests`

```rust
/// NaN ⇒ panic（原版 `ucomisd; jp → panic` 的那条路）。
```

### `L3362` — fn sort_scores_is_ascending()
- Scope: `mod tests`

```rust
/// 升序排 + 稳定性无关（`sort_by` 稳定，但这里只比数值序列）。
```

### `L3370–L3371` — fn variant_b_convergence_matches_disasm()
- Scope: `mod tests`

```rust
/// T115（`docs/06-verification.md` (6-162)）：变体 B 的收敛判据 = **计数分量相等 ∧ |Δscore| < 0.5**。
/// 逐条对应 `0x51dcd3`..`0x51dd03`（见 [`super::variant_b_converged`] 的文档）。
```

### `L3375` — `mod tests > fn variant_b_convergence_matches_disasm()`

```rust
// 计数不等 ⇒ 一律不收敛（`0x51dcde jne 0x51dd09`），哪怕分数没变
```

### `L3377` — `mod tests > fn variant_b_convergence_matches_disasm()`

```rust
// 计数相等 + |Δ| < 0.5 ⇒ 收敛（`0x51dd03 ja`）
```

### `L3380` — `mod tests > fn variant_b_convergence_matches_disasm()`

```rust
// 边界：|Δ| == 0.5 时 `ja` 不成立 ⇒ **不**收敛（严格小于）
```

### `L3382` — `mod tests > fn variant_b_convergence_matches_disasm()`

```rust
// NaN 分量：`ucomisd` 置 CF=ZF=1，`ja` 不成立 ⇒ 不收敛
```

### `L3385` — `mod tests > fn variant_b_convergence_matches_disasm()`

```rust
// ±inf：|inf - inf| = NaN ⇒ 不收敛；(inf, 0) ⇒ |Δ| = inf ⇒ 不收敛
```

### `L3388` — `mod tests > fn variant_b_convergence_matches_disasm()`

```rust
// -0.0 与 0.0：差为 +0.0 ⇒ 收敛
```
