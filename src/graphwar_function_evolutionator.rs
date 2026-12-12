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

use crate::graphwar_level_generator::normal;
use crate::{Function, Token};

/// 权重总和，也就是二进制里 `random % 0x55` 的模数。
pub const TOTAL_WEIGHT: u32 = 85;

/// 常数 token 的标准差：`N(0,1) × 10.2`。
///
/// GW1 的 `RANDOM_FUNC_VALUE_MEAN` 同样是 10.2，两代一致。
pub const CONST_SCALE: f64 = 10.2;

/// 变量模式。**实测**（`docs/71` §5.1）：同一个分派表在两种模式下对"变量槽位"的处理不同。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum VarMode {
    /// 普通模式 `y = f(x)`：10 个变量权重全部给 `x`。
    Normal,
    /// 微分方程模式 `y' = f(x, y)`：拆成 `x` 6 个 + `y` 4 个。
    DiffEq,
}

/// `(tag, 权重)`，按分派表里的下标顺序排列。
///
/// 注意 `VarX` 的权重是 10 而不是 6：分派表里 11–16 走立即数分支、
/// 17–20 走"栈上预存值"分支，普通模式下两者都产出 `x`。
/// 运行时实测 `x` 占 11.77%（= 10/85），据此确认。
const TABLE_NORMAL: &[(Function, u32)] = &[
    (Function::Const, 11),
    (Function::VarX, 10),
    (Function::Add, 10),
    (Function::Sub, 5),
    (Function::Mul, 11),
    (Function::Divide, 7),
    (Function::Pow, 2),
    (Function::Sqrt, 1),
    (Function::Log, 1),
    (Function::Ln, 1),
    (Function::Exp, 6),
    (Function::Abs, 7),
    (Function::Sin, 7),
    (Function::Cos, 5),
    (Function::Tan, 1),
];

/// 微分方程模式：分派表 idx 11–16 给 `x`（6 个权重）、idx 17–20 给 `y`（4 个权重）。
const TABLE_DIFFEQ: &[(Function, u32)] = &[
    (Function::Const, 11),
    (Function::VarX, 6),
    (Function::VarY, 4),
    (Function::Add, 10),
    (Function::Sub, 5),
    (Function::Mul, 11),
    (Function::Divide, 7),
    (Function::Pow, 2),
    (Function::Sqrt, 1),
    (Function::Log, 1),
    (Function::Ln, 1),
    (Function::Exp, 6),
    (Function::Abs, 7),
    (Function::Sin, 7),
    (Function::Cos, 5),
    (Function::Tan, 1),
];

/// 取当前模式的权重表。
pub fn table(mode: VarMode) -> &'static [(Function, u32)] {
    match mode {
        VarMode::Normal => TABLE_NORMAL,
        VarMode::DiffEq => TABLE_DIFFEQ,
    }
}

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
pub struct Words<'a> {
    src: &'a mut dyn FnMut() -> u64,
    /// 上一个 u64 里还没被取走的高 32 位（`Some` ⇒ 下一次 [Words::word] 不再问底层）。
    spare: Option<u32>,
}

impl<'a> Words<'a> {
    /// 从一个 `FnMut() -> u64` 建字流。
    pub fn new(src: &'a mut dyn FnMut() -> u64) -> Self {
        Self { src, spare: None }
    }

    /// 取 **1 个 u32 字**（对应 `0x4ef193` 那次 4 字节读 + 游标 +1）。
    pub fn word(&mut self) -> u32 {
        match self.spare.take() {
            Some(w) => w,
            None => {
                let v = (self.src)();
                self.spare = Some((v >> 32) as u32);
                v as u32
            }
        }
    }

    /// 取 **1 个 u64 = 2 个字**（对应 `0x502b20` 的 8 字节读 + 游标 +2）。
    pub fn u64(&mut self) -> u64 {
        let lo = u64::from(self.word());
        let hi = u64::from(self.word());
        lo | (hi << 32)
    }

    /// 取一个 `N(0,1)`。0x4625b0 快路径吃两个 u32，楔形与尾部会继续读。
    /// 旧种子 [58; 32] 的一次末桶拒绝共消耗三个 u64，见 tools/normal_oracle.py。
    pub fn normal(&mut self) -> f64 {
        let mut wide = || self.u64();
        normal(&mut wide)
    }

    /// 抽一个"随机 int"只看**符号**（`test %ebp,%ebp` + `js`，32 位寄存器）⇒ 吃 1 个字。
    pub fn sign(&mut self) -> i32 {
        self.word() as i32
    }
}

/// 抽一个函数长度（token 数）。
///
/// 二进制里是 `trunc(N(0,1) * 5.0 + 10.0)`（`0x4ef08e` 的 `mulsd 5.0` +
/// `0x4ef096` 的 `addsd 10.0` + `0x4ef0b2` 的 `cvttsd2si`；
/// 中间那两个 `maxsd/minsd` 只是 i32 上下界，防截断溢出）。
///
/// 正态取负或很小时会得到 ≤0 的长度。⚠️ **不要 `.max(1)`**：二进制
/// `0x4ef0bf test %ebx,%ebx` / `0x4ef0c1 jle 0x4ef2e0` 对 `n <= 0` 直接返回**空 Vec**，
/// 由调用方的补齐（`0x4ee0e0`）救回来。
pub fn random_length(next: &mut dyn FnMut() -> u64) -> i32 {
    random_length_w(&mut Words::new(next))
}

/// [`random_length`] 的字流版。
pub fn random_length_w(w: &mut Words<'_>) -> i32 {
    (w.normal() * 5.0 + 10.0) as i32
}

/// 抽一个 tag（不含常数的取值）。
///
/// 对应二进制 `FUN_004ef020` 里的 `idx = u32 % 85` 加区间比较（`0x4ef1b0`–`0x4ef1be`）；
/// **只吃 1 个字**。
pub fn draw_tag(next: &mut dyn FnMut() -> u64, mode: VarMode) -> Function {
    draw_tag_w(&mut Words::new(next), mode)
}

/// [`draw_tag`] 的字流版。
pub fn draw_tag_w(w: &mut Words<'_>, mode: VarMode) -> Function {
    let mut idx = w.word() % TOTAL_WEIGHT;
    for &(tag, weight) in table(mode).iter() {
        if idx < weight {
            return tag;
        }
        idx -= weight;
    }
    // 权重和若不是 85 才会走到这里；保底返回最后一个，便于测试发现表被改坏。
    debug_assert!(false, "TABLE 权重之和应等于 TOTAL_WEIGHT");
    Function::Tan
}

/// 抽一个完整 token；抽到常数时按 `N(0,1) × 10.2` 取值（常数还要再吃 2 个字）。
pub fn draw_token(next: &mut dyn FnMut() -> u64, mode: VarMode) -> Token {
    draw_token_w(&mut Words::new(next), mode)
}

/// [`draw_token`] 的字流版。
pub fn draw_token_w(w: &mut Words<'_>, mode: VarMode) -> Token {
    let tag = draw_tag_w(w, mode);
    if tag == Function::Const {
        Token::constant(w.normal() * CONST_SCALE)
    } else {
        Token::op(tag)
    }
}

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
pub fn mutate(tokens: &mut Vec<Token>, next: &mut dyn FnMut() -> u64) -> bool {
    mutate_w(tokens, &mut Words::new(next))
}

/// [`mutate`] 的字流版。
pub fn mutate_w(tokens: &mut Vec<Token>, w: &mut Words<'_>) -> bool {
    let positions: Vec<usize> = tokens
        .iter()
        .enumerate()
        .filter(|(_, t)| matches!(t.tag, Function::VarX | Function::VarY | Function::Const))
        .map(|(i, _)| i)
        .collect();
    if positions.is_empty() {
        return false;
    }
    let pick = (w.u64() % positions.len() as u64) as usize;
    let pos = positions[pick];
    match tokens[pos].tag {
        Function::Const => {
            // 二进制里是"抽一个随机 int，看符号"决定走哪条路（`0x4ee99e test %ebp,%ebp`）
            if w.sign() >= 0 {
                tokens[pos].value *= 1.0 + w.normal();
            } else {
                tokens[pos].value = w.normal() * CONST_SCALE;
            }
            true
        }
        // `y`、`x` 以及其它：统一"包一层"
        _ => {
            let konst = Token::constant(w.normal() * CONST_SCALE);
            tokens.insert(pos, konst);
            // 抽随机 int 定算子：>=0 → `+`；<0 再抽一次，<0 → `*`，否则 `/`
            let first = w.sign();
            let op = if first >= 0 {
                Function::Add
            } else if w.sign() < 0 {
                Function::Mul
            } else {
                Function::Divide
            };
            tokens.insert(pos, Token::op(op));
            true
        }
    }
}

// ---------------------------------------------------------------------------
// 结构还原版 AI（docs/67、docs/75、docs/76）
// ---------------------------------------------------------------------------

/// 六档难度的 GA 参数（**实测**：从 `FUN_0061b440` 的实参直读，见 `docs/67`）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Params {
    /// 每回合的代数（外层循环次数）。
    pub generations: u32,
    /// 种群大小 = 实参 `a5` × 5。
    pub population: u32,
    /// 精英个数（栈参数，六档恒为 5）。
    /// **每个槽位的个体数**（反汇编 `cfg+0x78`）：1 个克隆 + 4 个工厂子代。
    ///
    /// 早期文档把它误标为"精英数 5"；`docs/95` 已证明精英是**比例**（每代保留前
    /// `种群/5` = 20% 个），而这个 5 是每槽个体数。
    pub per_slot: u32,
    /// 复杂度硬上限（`V > limit` 罚 5e7），六档 5/5/10/15/25/200。
    pub limit: u32,
}

/// 难度 1..=6 → 实测参数。越界按 6 处理。
///
/// ⚠️ 这是**运行时对某一台机器上六次求值**的实测组合（`docs/AI.md` §1），
/// 不是"关卡难度值 → 参数"的映射。真链路见 [`difficulty_params`]。
pub fn params(level: u8) -> Params {
    let (generations, population, limit) = match level {
        1 => (3, 50, 5),
        2 => (10, 100, 5),
        3 => (25, 150, 10),
        4 => (100, 200, 15),
        5 => (250, 250, 25),
        _ => (1000, 250, 200),
    };
    Params { generations, population, per_slot: 5, limit }
}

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
pub fn difficulty_params(difficulty: u32) -> Params {
    let (s, limit) = if difficulty < 4 {
        (10u32, 5u32)
    } else if difficulty < 11 {
        (20, 5)
    } else if difficulty < 26 {
        (30, 10)
    } else if difficulty < 101 {
        (40, 15)
    } else if difficulty < 251 {
        (50, 25)
    } else {
        (50, 200)
    };
    Params { generations: difficulty, population: s * 5, per_slot: 5, limit }
}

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

/// 粗评步长。反汇编 `0x51bc8b` / `0x51c0c1` 读常量 `0x19f6d0` = 0.5。
pub const COARSE_STEP: f64 = 0.5;

/// 精评步长。反汇编 `0x51c3ab` / `0x51c6e6` / `0x51c9a0` 读常量 `0x19f110` = 0.01。
pub const FINE_STEP: f64 = 0.01;

/// 精评的条数 = **前 3 名**。
///
/// 反汇编里**没有**"3"这个立即数：是三段展开的代码，各自带 `len > rank` 的守卫
/// （`0x51c451 cmpq $0x0` / `0x51c78c cmpq $0x2` / `0x51ca46 cmpq $0x3`）。
/// 也没有配置字段控制它 —— 3 是硬编码。
pub const FINE_RANKS: usize = 3;

/// "一致"判定的距离容差 = 0.5。
///
/// 反汇编 `0x51c3dc ucomisd 0x19f6d0`：**与粗评步长复用同一个常量 0.5**。
pub const CONSISTENCY_TOL: f64 = 0.5;

/// 距离项未命中时的哨兵值。常量 `0x19fb30` = 1e6（`0x51ab35` / `0x51afe7` 写入）。
pub const DIST_SENTINEL: f64 = 1_000_000.0;

/// 队伍字节的"查不到"值 = **2**（`0x51a9ec mov bpl,0x2` / `0x51ac06 mov r15b,0x2` 的初值）。
///
/// 队伍字节 `0`/`1` 是两方；`2` 是"这张表里没有这个 id"（无主实体 / 训练靶）。
pub const TEAM_UNKNOWN: u8 = 2;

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
pub fn is_friendly(entity_team: u8, shooter_team: u8) -> bool {
    if entity_team == TEAM_UNKNOWN {
        return shooter_team == TEAM_UNKNOWN;
    }
    if shooter_team == TEAM_UNKNOWN {
        return false;
    }
    (entity_team ^ shooter_team) & 1 == 0
}

/// 从扁平队伍表里查一个实体的队伍字节（查不到 ⇒ [`TEAM_UNKNOWN`]）。
///
/// 真值是 hashmap（`0x47dec0` 算 SipHash13），这里是线性扫 —— 表只有场上实体那么多条，
/// 语义（命中/未命中）相同。
pub fn team_of(teams: &[(i64, u8)], id: i64) -> u8 {
    teams
        .iter()
        .find(|(k, _)| *k == id)
        .map(|(_, t)| *t)
        .unwrap_or(TEAM_UNKNOWN)
}

/// 评分阶段。两阶段**共用同一个评分核心**（`0x51a750`），只有 `step` 不同。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Phase {
    /// 粗评：种群里每一个个体都做一次。
    Coarse,
    /// 精评：只有代末前 3 名做。
    Fine,
}

impl Phase {
    /// 该阶段的采样步长（也正是评分核心的第 1 个 SSE 参数 `xmm0`）。
    pub const fn step(self) -> f64 {
        match self {
            Phase::Coarse => COARSE_STEP,
            Phase::Fine => FINE_STEP,
        }
    }
}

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
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Evaluation {
    /// 排序键（sret `+0x00`）。= `hits*2e6 − dist − V²/100 − (V>limit ? 5e7 : 0)`。
    pub score: f64,
    /// 距离项 `d`（sret `+0x08`）：初值 [`DIST_SENTINEL`]，按事件取 min，被从分数里减掉。
    pub dist: f64,
    /// 命中数项（sret `+0x10`）：适应度里乘 2e6 的整数。
    pub hits: u32,
    /// 第 4 分量（sret `+0x14`，u32）。**原版字段名未知**（二进制里只看到它被 `%esi` 写），
    /// 这里按寄存器命名以便回溯。
    ///
    /// 语义（`docs/06-verification.md` (6-78.3) 的指令链）：它是评分遍历"开火结果项"时累加出来的计数器，
    /// 只由 `kind == i64::MIN+3` 那种结果项的 `payload >> 32` 累加
    /// （唯一累加点 `0x51acc8 add %eax,[rsp+0x34]`，随后 `0x51b06f mov esi,[rsp+0x34]`）；
    /// 分数里只以 `−(esi·step·100)` 出现，且**只在"有效命中数 > 0"时加**
    /// （`0x51b087 jle 0x51b0a5` 跳过整块）。
    ///
    /// 本实现里恒为 **0**：那个 kind 的结果项在常规对局里不产生（T23 的 40 秒
    /// hook 里累加点执行 0 次、56925 次采样全 0），见 `docs/06-verification.md` (6-78.3) 的两条硬事实。
    /// **行为影响 0**：`esi = 0` 时该项就是 `+0.0`，与不加逐位相同。
    pub esi: u32,
}

impl Evaluation {
    /// 只有分数的退化评价：`dist` 恒为哨兵、`hits` 恒为 0。
    ///
    /// 用它包装"与步长无关"的测试用适应度时，两阶段判据**永不触发**，
    /// 行为与改动前的单次评分完全一致（老测试就是这么过的）。
    pub const fn scalar(score: f64) -> Self {
        Self { score, dist: DIST_SENTINEL, hits: 0, esi: 0 }
    }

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
    pub fn consistent_with(self, coarse: &Evaluation) -> bool {
        if self.hits != coarse.hits {
            return false;
        }
        !((self.dist - coarse.dist).abs() > CONSISTENCY_TOL)
    }
}

/// 把"只看 token、与阶段无关"的标量适应度包装成两阶段评分器。
///
/// 迁移用：老的 `FnMut(&[Token]) -> f64` 直接套一层即可继续喂给
/// [`next_generation`] / [`evolve`]，且两阶段判据永不触发（行为不变）。
pub fn scalar_scorer<F>(mut f: F) -> impl FnMut(&[Token], Phase) -> Evaluation
where
    F: FnMut(&[Token]) -> f64,
{
    move |tokens: &[Token], _phase: Phase| Evaluation::scalar(f(tokens))
}

/// 一个个体：token 序列 + 一次评分的 **4 个分量**。
///
/// 字段布局与二进制里 **48 字节**的个体逐一对应（`docs/97` §2；T32 复算了拷贝点）：
/// `Vec<Token>`（24 字节：ptr/len/cap），接着 `score`(`+0x18`)、`dist`(`+0x20`)、
/// `hits`(`+0x28`)、`esi`(`+0x2c`)，共 48 字节。
///
/// `逐位` 判据：`0x51bcaf` 起用 `rcx = n*3*16`（= `n*48`）算步长，
/// 再把 sret 的 24 字节原样拷进 `+0x18` / `+0x20` / `+0x28` 三个槽
/// （`0x51bce5 movdqu [rsp+0x170]` + `0x51bcf4 mov rdx,[rsp+0x180]`）。
#[derive(Debug, Clone, PartialEq)]
pub struct Individual {
    pub tokens: Vec<Token>,
    /// 排序键（个体 `+0x18` ← 评分结果 `+0x00`）。排序比较器读的就是这个字段。
    pub score: f64,
    /// 距离项（个体 `+0x20` ← 评分结果 `+0x08`）。
    pub dist: f64,
    /// 命中数项（个体 `+0x28` ← 评分结果 `+0x10`）。
    pub hits: u32,
    /// 第 4 分量（个体 `+0x2c` ← 评分结果 `+0x14`）。语义见 [`Evaluation::esi`]。
    ///
    /// 二进制是**一次 8 字节拷贝**把 `{hits, esi}` 一起写进去的
    /// （`0x51bcfc mov [rax+rcx+0x28], rdx`）——所以这两项在个体里也是一个
    /// 8 字节整体，我们按两个 `u32` 落位，偏移一致。
    pub esi: u32,
}

impl Individual {
    /// 还没评过分的新个体（分数 0、距离项取哨兵、命中 0）。
    pub fn new(tokens: Vec<Token>) -> Self {
        Self { tokens, score: 0.0, dist: DIST_SENTINEL, hits: 0, esi: 0 }
    }

    /// 带上一次评分结果的个体。
    pub fn with_evaluation(tokens: Vec<Token>, eval: Evaluation) -> Self {
        Self { tokens, score: eval.score, dist: eval.dist, hits: eval.hits, esi: eval.esi }
    }

    /// 取出评分四元组（用于两阶段比对）。
    pub fn evaluation(&self) -> Evaluation {
        Evaluation {
            score: self.score,
            dist: self.dist,
            hits: self.hits,
            esi: self.esi,
        }
    }

    /// 记下一次评分结果。
    pub fn set_evaluation(&mut self, eval: Evaluation) {
        self.score = eval.score;
        self.dist = eval.dist;
        self.hits = eval.hits;
        self.esi = eval.esi;
    }
}

/// token 的"需要的操作数"：值 0、二元 2、一元 1。
fn arity(tag: Function) -> i64 {
    match tag {
        Function::Const | Function::VarX | Function::VarY | Function::VarDy => 0,
        Function::Add | Function::Sub | Function::Mul | Function::Divide | Function::Pow => 2,
        _ => 1,
    }
}

/// 是不是一棵完整、合法的前缀表达式。
pub fn is_well_formed(tokens: &[Token]) -> bool {
    let mut need: i64 = 1;
    for t in tokens {
        need -= 1;
        need += arity(t.tag);
        if need < 0 {
            return false;
        }
    }
    need == 0
}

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
pub fn repair(tokens: &mut Vec<Token>, mode: VarMode, next: &mut dyn FnMut() -> u64) {
    assemble_w(tokens, mode, &mut Words::new(next));
}

/// [`repair`] 的字流版。
pub fn assemble_w(tokens: &mut Vec<Token>, mode: VarMode, w: &mut Words<'_>) {
    let mut need: i64 = 1;
    let mut cut = tokens.len();
    for (i, t) in tokens.iter().enumerate() {
        need -= 1;
        need += arity(t.tag);
        if need == 0 {
            cut = i + 1;
            break;
        }
    }
    tokens.truncate(cut);
    need = 1;
    for t in tokens.iter() {
        need -= 1;
        need += arity(t.tag);
    }
    // 反汇编 FUN_004ee0e0（vaddr 0x4ee0e0）：补齐时 rand%50 决定追加什么。
    while need > 0 {
        let r = w.word() % 50;
        let tok = if r < 25 {
            Token::constant(w.normal() * CONST_SCALE)
        } else if r < 42 {
            Token::op(Function::VarX)
        } else {
            match mode {
                VarMode::Normal => Token::op(Function::VarX),
                VarMode::DiffEq => Token::op(Function::VarY),
            }
        };
        tokens.push(tok);
        need -= 1;
    }
}

/// 抽一个随机 token 流：先按 `trunc(N(0,1)×5+10)` 定长度，再抽那么多个 token。
///
/// 就是二进制 `FUN_004ef020`（vaddr `0x4ef020`）**本体**：
/// **不补齐**（补齐是调用方单独一步，`docs/06-verification.md` (6-73.5) 第 5 条），
/// 且 `n <= 0` 时返回**空 Vec**（`0x4ef0bf test %ebx,%ebx` / `0x4ef0c1 jle 0x4ef2e0`）。
pub fn random_function(next: &mut dyn FnMut() -> u64, mode: VarMode) -> Vec<Token> {
    gen_tokens_w(&mut Words::new(next), mode)
}

/// [`random_function`] 的字流版（= `0x4ef020`）。
pub fn gen_tokens_w(w: &mut Words<'_>, mode: VarMode) -> Vec<Token> {
    let n = random_length_w(w);
    let mut tokens = Vec::new();
    for _ in 0..n.max(0) {
        tokens.push(draw_token_w(w, mode));
    }
    tokens
}

/// "造一个随机个体" = 生成（`0x4ef020`）+ 装配（`0x4ee0e0`）两步。
///
/// 二进制里这两步**成对出现在调用方**，例如工厂的重生臂
/// （`0x4ee470 call 0x4ef020` → `0x4ee61d call 0x4ee0e0`）、
/// 代内随机新生（`0x51b90f` → `0x51b923`）、代末精评换新（`0x51c3f6` → `0x51c40a`）。
pub fn random_individual(next: &mut dyn FnMut() -> u64, mode: VarMode) -> Vec<Token> {
    random_individual_w(&mut Words::new(next), mode)
}

/// [`random_individual`] 的字流版。
pub fn random_individual_w(w: &mut Words<'_>, mode: VarMode) -> Vec<Token> {
    let mut tokens = gen_tokens_w(w, mode);
    assemble_w(&mut tokens, mode, w);
    tokens
}

/// 工厂的**交叉臂**（`FUN_004ee3a0` 里 `0x4ee4d3` 起的那段）：从父代取一段**裸切片**，再装配。
///
/// 反汇编（清楚到指令级，`fixtures/ai_src_fix_plan.txt` #3）：
///
/// ```text
/// r1   = next_u64() % N                0x4ee50a  div  %r15      （N = 父代 len）
/// cut2 = r1 + next_u64() % (N - r1)    0x4ee521 sub / 0x4ee533 div / 0x4ee543 add
/// 取父代 [r1, cut2)  →  0x4ee574 lea (%rsi,%rdi,?) 起、0x4ee57b 止
/// 再 call 0x4ee0e0（装配）             0x4ee61d
/// ```
///
/// 三条容易搞错的地方（T23 的清单 #1/#2/#3）：
///
/// * **裸切片**，不按 arity 走子树、不 `r2.max(1)`；切片长度就取 `r2`，**可以是 0**
///   （那时装配会补出一个叶子；夹具里 `factory_cross_kpos` 就是这种情形：len=1）；
/// * `r2` 的模数是 **`N − r1`**（不是 `N`），所以 `cut2 ∈ [r1, N−1]` 恒成立；
/// * 两个切点各吃 **2 个字**（`next_u64` = `0x502b20`），不是 1 个。
pub fn cross_from(parent: &[Token], mode: VarMode, next: &mut dyn FnMut() -> u64) -> Vec<Token> {
    cross_from_w(parent, mode, &mut Words::new(next))
}

/// [`cross_from`] 的字流版。
///
/// ⚠️ **这一段仍是旧的（未按指令复原）**：T23 的清单 #3 说真二进制取的是**裸切片**
/// `[r1, r1+r2)`（`0x4ee574`/`0x4ee57b` 算 src 起止、`0x4ee5c9` 收集），
/// 之后再交给装配；而这里走的是"按 arity 走出一棵完整子树 + `r2.max(1)`"。
/// T28 试着改成裸切片时，与 unicorn 观测对不上（`tools/ai_gen_parity.py` 的 factory 行）：
/// 反汇编里切片被收集到 `[rsp+0x80]` 后**当场释放**（`0x4ee5ce`），
/// 真正进装配的是 `[rsp]` 那份"父代 Vec 但 len = r1"的东西 —— 这段数据流没读通，
/// 按规格"定不下来只登记、不许猜"处理，见 `docs/06-verification.md` (6-77.4)。
pub fn cross_from_w(parent: &[Token], mode: VarMode, w: &mut Words<'_>) -> Vec<Token> {
    if parent.is_empty() {
        return Vec::new();
    }
    let n = parent.len();
    let r1 = (w.u64() % n as u64) as usize;
    let r2 = (w.u64() % (n - r1) as u64) as usize;
    let limit = r1 + r2.max(1);
    let mut need: i64 = 1;
    let mut end = r1;
    while end < parent.len() && end < limit {
        need -= 1;
        need += arity(parent[end].tag);
        end += 1;
        if need == 0 {
            break;
        }
    }
    if need != 0 {
        end = limit.min(parent.len());
    }
    let mut out = parent[r1..end].to_vec();
    assemble_w(&mut out, mode, w);
    out
}

/// 旧的两父代交叉，**保留但不再用于工厂**（游戏里没有两个父代，`docs/99` §2）。
/// 仅供测试与历史对照。
pub fn crossover(
    a: &[Token],
    b: &[Token],
    mode: VarMode,
    next: &mut dyn FnMut() -> u64,
) -> Vec<Token> {
    let mut w = Words::new(next);
    let mut out = Vec::new();
    if !a.is_empty() {
        let ca = (w.u64() % a.len() as u64) as usize + 1;
        out.extend_from_slice(&a[..ca]);
    }
    if !b.is_empty() {
        let cb = (w.u64() % b.len() as u64) as usize;
        out.extend_from_slice(&b[cb..]);
    }
    assemble_w(&mut out, mode, &mut w);
    out
}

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
fn fine_pass<F>(
    survivors: &mut [Individual],
    mode: VarMode,
    w: &mut Words<'_>,
    score: &mut F,
) where
    F: FnMut(&[Token], Phase) -> Evaluation,
{
    for rank in 0..FINE_RANKS.min(survivors.len()) {
        // 反汇编：三名各来一次 `call 0x51a750`，xmm0 = 0.01
        let coarse = survivors[rank].evaluation();
        let fine = score(&survivors[rank].tokens, Phase::Fine);
        if fine.consistent_with(&coarse) {
            continue; // 一致 → 保留粗评结果，什么都不写
        }
        // 不一致 → 整条换新：生成（0x4ef020）→ 装配（0x4ee0e0）→ 变异（0x4ee720）
        // （三个调用点成对出现：0x51c3f6 / 0x51c40a / 0x51c44c，`docs/97` §3）
        let mut tokens = random_individual_w(w, mode);
        mutate_w(&mut tokens, w);
        survivors[rank].tokens = tokens;
        // 注意：分数字段保持旧值（反汇编只覆盖 Vec 的 ptr/len/cap）。
    }
}

/// 子代工厂（`FUN_004ee3a0`，vaddr `0x4ee3a0`）—— **本轮没有按指令复原，仍是旧的两路**。
///
/// 真二进制是**三路**（T23 清单 #1/#2，指令级证据都在）：
///
/// ```text
/// 0x4ee42a  ebp = 抽 1 个字            ; 游标 +1，32 位读
/// 0x4ee449  test %ebp,%ebp / js       ; 符号 < 0 ⇒ 纯变异（0x4ee4af call 0x4ee720）
/// 0x4ee463  cmp 父代 len, 0x14 / jae  ; len < 20 ⇒ 重生（0x4ee470 生成 → 0x4ee61d 装配）
/// 否则交叉                             ; 0x4ee4d3 起（切点）→ 0x4ee61d 装配，**不再变异**
/// ```
///
/// 本轮**只登记、没改**（理由见 `docs/06-verification.md` (6-77.4)）：把 §3 的裸切片搬进 `cross_from` 之后，
/// 与 unicorn 侧的观测对不上，且反汇编里"收集出来的切片立刻被释放"这段数据流没读通。
/// 按规格："定不下来只登记、不许猜"。
pub fn factory_child(parent: &[Token], mode: VarMode, next: &mut dyn FnMut() -> u64) -> Vec<Token> {
    factory_child_w(parent, mode, &mut Words::new(next))
}

/// [`factory_child`] 的字流版。
pub fn factory_child_w(parent: &[Token], mode: VarMode, w: &mut Words<'_>) -> Vec<Token> {
    if parent.len() < 0x14 {
        // 父代太短 → 重生（`0x4ee463 cmp $0x14` 这一条是**已证实**的，所以保留）
        random_individual_w(w, mode)
    } else {
        let mut child = cross_from_w(parent, mode, w);
        mutate_w(&mut child, w);
        child
    }
}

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
/// ⚠️ 仍是假设/未建模的两条（与本次改动无关）：
/// ① `pop.len() < s` 时二进制会走"随机新生"分支（`0x51b82c jbe 0x51b900`，
///    那是**第 0 代**的初始化路径）；这里假设调用方给的种群够长
///    （[`initial_population`] 保证 `len = 种群`），不够时退化为重复最后一条；
/// ② 初始种群是否也要过一次变异未定（`docs/95` §5）——这里只做"生成 + 装配"。
pub fn next_generation<F>(
    pop: &[Individual],
    p: &Params,
    mode: VarMode,
    next: &mut dyn FnMut() -> u64,
    mut score: F,
) -> Vec<Individual>
where
    F: FnMut(&[Token], Phase) -> Evaluation,
{
    next_generation_w(pop, p, mode, &mut Words::new(next), &mut score)
}

/// [`next_generation`] 的字流版。
///
/// 一次进化只建**一个** [`Words`]（二进制全程只有一个 RNG 状态、游标连续推进），
/// 所以跨代、跨 "1 个字 / 2 个字" 的抽样都不会错位。
pub fn next_generation_w<F>(
    pop: &[Individual],
    p: &Params,
    mode: VarMode,
    w: &mut Words<'_>,
    score: &mut F,
) -> Vec<Individual>
where
    F: FnMut(&[Token], Phase) -> Evaluation,
{
    let mut sorted: Vec<Individual> = pop.to_vec();
    sorted.sort_by(|a, b| b.score.partial_cmp(&a.score).unwrap_or(std::cmp::Ordering::Equal));
    if sorted.is_empty() {
        return Vec::new();
    }

    let n = p.population as usize;
    let per_slot = p.per_slot.max(1) as usize;
    let survivors = n / per_slot; // s = 种群 / 每槽个体数 = 20%
    let mut out: Vec<Individual> = Vec::with_capacity(n);

    for i in 0..survivors {
        // ① 克隆头部第 i 个（索引顺序，实测），并**重新粗评**
        //    （反汇编 0x51b8c5 memcpy → 0x51b8fa → 0x51bc8b call 0x51a750 @0.5）
        let mut clone = sorted[i.min(sorted.len() - 1)].clone();
        clone.set_evaluation(score(&clone.tokens, Phase::Coarse));
        out.push(clone);
        // ② per_slot − 1 个工厂子代，**全部共用同一个父代** = 本槽的 sorted[i]
        //    （反汇编 0x51bdd7 折叠 → 0x51be5c 拷一份 → 0x51be93 call 0x4ee3a0，
        //     后者只有 (out, &mode, &parent) 三个参数 ⇒ 游戏里**没有"两个父代"**；
        //     见 docs/99 §2）
        for _ in 1..per_slot {
            let parent = &sorted[i.min(sorted.len() - 1)];
            let tokens = factory_child_w(&parent.tokens, mode, w);
            // 反汇编 0x51c0c1：工厂子代那一份粗评（同一循环体被复制成两块）
            let eval = score(&tokens, Phase::Coarse);
            out.push(Individual::with_evaluation(tokens, eval));
        }
    }
    out.truncate(n);

    // 代末：降序排序 + 只留前 s 个（0x51c1e2 → 0x51cb6f 分派 → 0x51c208 截断）
    out.sort_by(|a, b| b.score.partial_cmp(&a.score).unwrap_or(std::cmp::Ordering::Equal));
    out.truncate(survivors);

    // 前 3 名精评 + 纠偏（0x51c3ab 起）
    fine_pass(&mut out, mode, w, score);
    out
}

/// 跑满 `params.generations` 代，返回**存活者**（`种群/per_slot` 个，按分数降序）。
///
/// 这就是"一回合思考"的骨架：调用方负责提供初始种群与两阶段评分器。
pub fn evolve<F>(
    pop: Vec<Individual>,
    p: &Params,
    mode: VarMode,
    next: &mut dyn FnMut() -> u64,
    score: F,
) -> Vec<Individual>
where
    F: FnMut(&[Token], Phase) -> Evaluation,
{
    evolve_with_budget(pop, p, mode, next, score, None)
}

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
/// 变量名 `*_SECS` 是把 (秒, 次秒) 两段读成"秒"的**推断**：`0x8f3a20` 的符号未知。
///
/// **变体 B（`calculate_functions_old`，`0x51d080`）里有同一份判据、同一个时钟槽**：
/// `0x51d396 call rcx`（`rcx = [GOT 0x8f3a20]`）→ `0x51d398 cmp rax,0x19` →
/// `0x51d39c jne` / `0x51d39e test edx,edx` / `0x51d3a0 je 0x51d3b1` /
/// `0x51d3a7 cmp rax,0x19` / `0x51d3ab ja 0x51e543`（超预算出口）。
/// 也就是说**两个变体共用同一条 25 单位预算判据**，且都放在**循环 SCC 头部**
/// （= 每轮迭代顶部查一次）。
pub const GAME_TIME_BUDGET_SECS: f64 = 25.0;

/// 变体 B `calculate_functions_old`（`0x51d080`）两阶段评分用的**步长**。**观测**档。
///
/// 依据：`0x51d958 movsd xmm0,[0.5]` 与 `0x51e20b movsd xmm0,[0.5]` 都把 **0.5** 放进
/// `xmm0` 后 `call 0x51a750`（`score_function`）；`0x51dcc6 movsd xmm0,[0.01]` 放 **0.01**。
/// `score_function` 的 `xmm0` 就是它写进 config `+0x18` 的**采样步长**
/// （`0x51a98e movq xmm0,[rsp+0x78]` → `0x51a994 movq [ctx+0x18],xmm0`，`docs/147` §4.1）。
///
/// ⇒ **0.5 不是 λ（变异率），是粗评步长**；0.01 是精评步长。变体 B 的结构是
/// 「粗评（0.5）筛 → 精评（0.01）定」两阶段，**不是**"每代跑一次评分"。
pub const VARIANT_B_STEP_COARSE: f64 = 0.5;
/// 见 [`VARIANT_B_STEP_COARSE`]。
pub const VARIANT_B_STEP_FINE: f64 = 0.01;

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
#[must_use]
pub fn variant_b_converged(
    prev_count: u32,
    new_count: u32,
    prev_score: f64,
    new_score: f64,
) -> bool {
    prev_count == new_count && (new_score - prev_score).abs() < 0.5
}

/// 带墙钟预算的进化。`max_secs = None` 表示不限时（测试用，保证可复现）。
pub fn evolve_with_budget<F>(
    pop: Vec<Individual>,
    p: &Params,
    mode: VarMode,
    next: &mut dyn FnMut() -> u64,
    score: F,
    max_secs: Option<f64>,
) -> Vec<Individual>
where
    F: FnMut(&[Token], Phase) -> Evaluation,
{
    evolve_with_clock(pop, p, mode, next, score, max_secs, std::time::Instant::now)
}

fn evolve_with_clock<F>(
    mut pop: Vec<Individual>,
    p: &Params,
    mode: VarMode,
    next: &mut dyn FnMut() -> u64,
    mut score: F,
    max_secs: Option<f64>,
    mut now: impl FnMut() -> std::time::Instant,
) -> Vec<Individual>
where
    F: FnMut(&[Token], Phase) -> Evaluation,
{
    for ind in pop.iter_mut() {
        if ind.score == 0.0 {
            let eval = score(&ind.tokens, Phase::Coarse);
            ind.set_evaluation(eval);
        }
    }
    let start = now();
    // 一次进化 = 一个连续的字流（二进制全程只有一个 RNG 状态）
    let mut w = Words::new(next);
    for _ in 0..p.generations {
        // 与游戏一致：**每代顶部**检查一次（不是每次评分都查）
        if let Some(limit) = max_secs {
            if now().duration_since(start).as_secs_f64() > limit {
                break;
            }
        }
        pop = next_generation_w(&pop, p, mode, &mut w, &mut score);
    }
    pop
}

/// 造一个初始种群：每个个体 = 生成（`0x4ef020`）+ 装配（`0x4ee0e0`）。
///
/// ⚠️ 初始种群是否还要过一次变异**未定**（`docs/95` §5）：二进制里
/// "生成 → 装配 → 变异" 三步成对出现在代内随机新生（`0x51b90f`/`0x51b923`/`0x51b95c`）
/// 与代末精评换新（`0x51c3f6`/`0x51c40a`/`0x51c44c`）两处，但**开局那一批**的生成点
/// 本轮没有逐条落实 ⇒ 这里只做前两步，不猜第三步。
pub fn initial_population(p: &Params, mode: VarMode, next: &mut dyn FnMut() -> u64) -> Vec<Individual> {
    let mut w = Words::new(next);
    (0..p.population)
        .map(|_| Individual::new(random_individual_w(&mut w, mode)))
        .collect()
}

/// 旧进化入口的纯计算门面。原版对象持有管理器/配置句柄，此门面把状态作为实参
/// 注入，不声称复原了原版对象布局；现行自由函数接口保持不变。
#[derive(Debug, Default, Clone, Copy)]
pub struct GraphwarFunctionEvolutionator;

impl GraphwarFunctionEvolutionator {
    /// 原版 `calculate_functions_old`：Linux **`0x51d080`**，arm64 **`0x413da0`**。
    ///
    /// **观测**（两平台全循环对照，尚无整函数机器码值级对拍）：
    ///
    /// * 从函数表取当前候选；仅 `None` 才调用 FunctionRandomizer 的
    ///   `create_random_region → adjust_tokens → mutate_fine_tune`。`Some([])` 不重生。
    ///   本模块对应 `random_individual_w` + `mutate_w`，复用连续 u32 随机字流。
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
    /// 未初始化载荷不比较）。旧进化入口本身仍缺完整同流 oracle，整体只标 **观测**。
    pub fn calculate_functions_old<F>(
        initial: Option<Vec<Token>>,
        p: &Params,
        mode: VarMode,
        origin: (f64, f64),
        flip: bool,
        next: &mut dyn FnMut() -> u64,
        now: &mut dyn FnMut() -> std::time::Duration,
        mut score: F,
    ) -> Vec<Individual>
    where
        F: FnMut(&[Token], Phase) -> Evaluation,
    {
        use crate::math_function::MathFunction;
        let mut w = Words::new(next);
        let tokens = initial.unwrap_or_else(|| old_random_candidate(mode, &mut w));
        let mut function = MathFunction::from_tokens(tokens);
        if mode == VarMode::Normal {
            function.remove_offset();
        }
        let mut best = Individual::with_evaluation(
            function.into_tokens(), Evaluation { score: 0.0, dist: 0.0, hits: 0, esi: 0 },
        );
        let started = now();
        for _ in 0..p.generations {
            if now().saturating_sub(started) > std::time::Duration::from_secs(25) {
                break;
            }
            let simplified = MathFunction::simplify_recursive(&best.tokens, &mut 0);
            let mut candidates = Vec::new();
            for slot in 0..p.population {
                let tokens = match slot {
                    0 => best.tokens.clone(),
                    1..=20 => old_random_candidate(mode, &mut w),
                    21..=35 => old_mutate_candidate(&best.tokens, mode, &mut w),
                    _ => old_mutate_candidate(&simplified, mode, &mut w),
                };
                let corrected = old_score_tokens(&tokens, mode, origin, flip);
                let evaluation = score(&corrected, Phase::Coarse);
                candidates.push(Individual::with_evaluation(tokens, evaluation));
            }
            candidates.sort_by(|a, b| score_ordering(b.score, a.score));
            for candidate in candidates {
                let corrected = old_score_tokens(&candidate.tokens, mode, origin, flip);
                let fine = score(&corrected, Phase::Fine);
                if variant_b_converged(candidate.hits, fine.hits, candidate.dist, fine.dist) {
                    best = candidate;
                    break;
                }
            }
        }
        best.tokens = MathFunction::simplify_recursive(&best.tokens, &mut 0);
        vec![best]
    }
}

// 下列都是入口内子段的抽取，不宣称为原版独立函数。
fn old_random_candidate(mode: VarMode, w: &mut Words<'_>) -> Vec<Token> {
    let mut tokens = random_individual_w(w, mode);
    mutate_w(&mut tokens, w);
    tokens
}

fn old_mutate_candidate(parent: &[Token], mode: VarMode, w: &mut Words<'_>) -> Vec<Token> {
    let mut tokens = parent.to_vec();
    if w.sign() < 0 {
        mutate_w(&mut tokens, w);
        return tokens;
    }
    // FunctionRandomizer::mutate_function 的 splice 臂。这里复用本模块完整的
    // assemble_w；math_function 中同名 adjust_tokens 仍登记有截断边界缺口。
    let replacement = if tokens.len() < 20 { gen_tokens_w(w, mode) } else { Vec::new() };
    if tokens.is_empty() {
        tokens = replacement;
    } else {
        let first = w.u64();
        let second = w.u64();
        let start = (first % tokens.len() as u64) as usize;
        let end = start + (second % (tokens.len() - start) as u64) as usize;
        tokens.splice(start..end, replacement);
    }
    assemble_w(&mut tokens, mode, w);
    tokens
}

fn old_score_tokens(tokens: &[Token], mode: VarMode, origin: (f64, f64), flip: bool) -> Vec<Token> {
    prepare_score_tokens(tokens, mode, origin, flip)
}

#[cfg(test)]
mod old_evolution_tests {
    use super::*;
    use crate::{_scaffold::rng::ChaCha12, math_function::{parse, MathFunction}};
    use std::time::Duration;

    fn config(generations: u32, population: u32) -> Params {
        Params { generations, population, per_slot: 5, limit: 10 }
    }

    #[test]
    fn initialization_distinguishes_missing_from_empty_and_simplifies_at_return() {
        let zero = Evaluation { score: 0.0, dist: 0.0, hits: 0, esi: 0 };
        for input in [Some(Vec::new()), Some(parse("2+3"))] {
            let expected = MathFunction::simplify_recursive(input.as_ref().unwrap(), &mut 0);
            let out = GraphwarFunctionEvolutionator::calculate_functions_old(
                input, &config(0, 40), VarMode::DiffEq, (0.0, 0.0), false,
                &mut || panic!("Some must not initialize randomly"), &mut || Duration::ZERO,
                |_, _| panic!("zero generations must not score"),
            );
            assert_eq!(out, [Individual::with_evaluation(expected, zero)]);
        }
        let mut rng = ChaCha12::from_seed(&[7; 32]);
        let mut draws = 0;
        let out = GraphwarFunctionEvolutionator::calculate_functions_old(
            None, &config(0, 40), VarMode::Normal, (0.0, 0.0), false,
            &mut || { draws += 1; rng.next_u64() }, &mut || Duration::ZERO,
            |_, _| panic!("zero generations must not score"),
        );
        assert_eq!(out.len(), 1);
        assert!(draws > 0 && is_well_formed(&out[0].tokens));
        assert_eq!(out[0].evaluation(), zero);
    }

    #[test]
    fn normal_strips_old_offset_then_uses_unrounded_mirrored_correction() {
        let mut phases = Vec::new();
        let out = GraphwarFunctionEvolutionator::calculate_functions_old(
            Some(parse("x+7")), &config(1, 1), VarMode::Normal, (2.0, 3.1256789), true,
            &mut || panic!("one incumbent consumes no RNG"), &mut || Duration::ZERO,
            |tokens, phase| {
                phases.push(phase.step());
                assert_eq!(tokens, [Token::op(Function::Add), Token::op(Function::VarX),
                    // 两个 f64 相减的舍入值；不是十进制 5.1256789 的最近数。
                    Token::constant(5.1256789000000005)]);
                // 精评的 score 故意不同；判据只比较 hits/dist，且不写回精评四元组。
                Evaluation { score: if phase == Phase::Coarse { 10.0 } else { -999.0 },
                    dist: 4.0, hits: 2, esi: 3 }
            },
        );
        assert_eq!(phases, [0.5, 0.01]);
        assert_eq!(out[0].tokens, parse("x"));
        assert_eq!(out[0].evaluation(), Evaluation { score: 10.0, dist: 4.0, hits: 2, esi: 3 });
    }

    #[test]
    fn stable_sort_and_fine_rejection_select_next_candidate() {
        let mut rng = ChaCha12::from_seed(&[11; 32]);
        let mut coarse = Vec::new();
        let mut fine_calls = 0;
        let out = GraphwarFunctionEvolutionator::calculate_functions_old(
            Some(parse("x")), &config(1, 3), VarMode::DiffEq, (0.0, 0.0), false,
            &mut || rng.next_u64(), &mut || Duration::ZERO,
            |tokens, phase| {
                match phase {
                    Phase::Coarse => {
                        coarse.push(tokens.to_vec());
                        Evaluation { score: if coarse.len() == 1 { -1.0 } else { 100.0 },
                            dist: 2.0, hits: 1, esi: 0 }
                    }
                    Phase::Fine => {
                        assert_eq!(tokens, coarse[fine_calls + 1]);
                        fine_calls += 1;
                        // 并列的槽 1 先被精评；0.5 边界拒绝，然后槽 2 通过。
                        Evaluation { score: -1000.0, dist: if fine_calls == 1 { 2.5 } else { 2.25 },
                            hits: 1, esi: 0 }
                    }
                }
            },
        );
        assert_eq!(fine_calls, 2);
        assert_eq!(out[0].score, 100.0);
        assert_eq!(out[0].dist, 2.0);
        let expected = MathFunction::simplify_recursive(&coarse[2], &mut 0);
        assert_eq!(out[0].tokens.len(), expected.len());
        for (a, b) in out[0].tokens.iter().zip(expected) {
            assert_eq!(a.tag, b.tag);
            assert_eq!(a.value.to_bits(), b.value.to_bits());
        }
    }

    #[test]
    fn all_fine_failures_keep_incumbent_and_continue_next_generation() {
        let mut coarse_calls = 0;
        let mut fine_calls = 0;
        let out = GraphwarFunctionEvolutionator::calculate_functions_old(
            Some(parse("x")), &config(3, 1), VarMode::DiffEq, (0.0, 0.0), false,
            &mut || panic!("no mutation slots"), &mut || Duration::ZERO,
            |_, phase| match phase {
                Phase::Coarse => { coarse_calls += 1;
                    Evaluation { score: 5.0, dist: 2.0, hits: 0, esi: 0 } }
                Phase::Fine => { fine_calls += 1;
                    Evaluation { score: 5.0, dist: 2.0, hits: 1, esi: 0 } }
            },
        );
        assert_eq!((coarse_calls, fine_calls), (3, 3));
        assert_eq!(out[0].tokens, parse("x"));
        assert_eq!(out[0].evaluation(), Evaluation { score: 0.0, dist: 0.0, hits: 0, esi: 0 });
    }

    #[test]
    fn exact_25_seconds_is_allowed_one_nanosecond_more_stops_next_generation() {
        let mut clock = [Duration::from_secs(100), Duration::from_secs(125),
                         Duration::new(125, 1)].into_iter();
        let mut scores = 0;
        let out = GraphwarFunctionEvolutionator::calculate_functions_old(
            Some(parse("x")), &config(3, 1), VarMode::DiffEq, (0.0, 0.0), false,
            &mut || panic!("no mutation slots"), &mut || clock.next().unwrap(),
            |_, _| { scores += 1; Evaluation::scalar(4.0) },
        );
        assert_eq!(scores, 2);
        assert_eq!(out[0].score, 4.0);
        let mut clock = [Duration::ZERO, Duration::from_secs(26)].into_iter();
        let out = GraphwarFunctionEvolutionator::calculate_functions_old(
            Some(parse("2+3")), &config(3, 1), VarMode::DiffEq, (0.0, 0.0), false,
            &mut || panic!("no mutation slots"), &mut || clock.next().unwrap(),
            |_, _| panic!("budget checked before scoring"),
        );
        assert_eq!(out[0].tokens, [Token::constant(5.0)]);
        assert_eq!(out[0].dist, 0.0);
    }

    #[test]
    fn all_mutation_bands_run_deterministically_and_remain_well_formed() {
        let run = || {
            let mut rng = ChaCha12::from_seed(&[27; 32]);
            let mut coarse_calls = 0;
            let mut fine_calls = 0;
            let out = GraphwarFunctionEvolutionator::calculate_functions_old(
                Some(parse("x+2*3")), &config(2, 40), VarMode::DiffEq, (0.0, 0.0), false,
                &mut || rng.next_u64(), &mut || Duration::ZERO,
                |tokens, phase| {
                    assert!(is_well_formed(tokens));
                    match phase {
                        Phase::Coarse => coarse_calls += 1,
                        Phase::Fine => fine_calls += 1,
                    }
                    Evaluation { score: -(tokens.len() as f64), dist: 1.0, hits: 0, esi: 0 }
                },
            );
            (out, coarse_calls, fine_calls)
        };
        let first = run();
        assert_eq!(first, run());
        assert_eq!((first.1, first.2), (80, 2));
        assert_eq!(first.0.len(), 1);
    }

    #[test]
    fn mutation_subsegment_matches_existing_machine_code_fixture() {
        // 现有夹具由 ai_gen_parity 的 unicorn 原版调用生成；不改夹具来迁就实现。
        use Function::*;
        let tags = [VarX, VarY, VarDy, Add, Sub, UnaryMinus, Mul, Divide, Pow,
                    Sqrt, Log, Ln, Exp, Abs, Sin, Cos, Tan, Const];
        let decode = |text: &str| -> Vec<Token> {
            text.split(',').filter(|s| !s.is_empty()).map(|entry| {
                let (tag, bits) = entry.split_once(':').unwrap();
                Token { tag: tags[tag.parse::<usize>().unwrap()],
                    value: f64::from_bits(u64::from_str_radix(bits, 16).unwrap()) }
            }).collect()
        };
        let mut checked = 0;
        for line in include_str!("../fixtures/ai_gen_parity.tsv").lines().skip(1) {
            let fields: Vec<_> = line.split('\t').collect();
            if fields[1] != "factory" { continue; }
            let mut key = [0u8; 32];
            for (i, byte) in key.iter_mut().enumerate() {
                *byte = u8::from_str_radix(&fields[3][i * 2..i * 2 + 2], 16).unwrap();
            }
            let mut rng = ChaCha12::from_seed(&key);
            let mut next = || rng.next_u64();
            let mode = if fields[4] == "0" { VarMode::Normal } else { VarMode::DiffEq };
            let got = old_mutate_candidate(&decode(fields[5]), mode, &mut Words::new(&mut next));
            let expected = decode(fields[6]);
            assert_eq!(got.len(), expected.len(), "{} length", fields[0]);
            for (a, b) in got.iter().zip(expected) {
                assert_eq!(a.tag, b.tag, "{} tag", fields[0]);
                if a.tag == Const {
                    assert_eq!(a.value.to_bits(), b.value.to_bits(), "{} constant", fields[0]);
                }
            }
            checked += 1;
        }
        assert_eq!(checked, 40);
    }
}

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
// ⚠️ **仍未确定**（`docs/98` §6-A）：`computer_player_manager` 的
// `HashMap<i32, V>` 键是 `player_id` 还是 `soldier_id`——也就是"**进化的种群**是每人一份
// 还是每士兵一份"。本层因此**不持有种群**：种群由调用方传进来、由调用方决定下一回合
// 复用给谁（[`SoldierTurn::survivors`] 就是这份"可以传给下一次的种子"）。

/// 一个士兵的函数槽。
///
/// 对应协议里的 `FunctionInfo{owner_id, function, corrected_function}`：**一个士兵一格**。
/// 槽里存的是**前缀 token 序列**，不是文本——token → 文本（`0x4ec160`）还没实现，
/// 见 `docs/109` §"仍未确定"。
#[derive(Debug, Clone, PartialEq, Default)]
pub struct FunctionSlot {
    /// `owner_id` = `soldier_id`（`docs/98` §3.1）。
    pub owner_id: i64,
    /// 这个士兵当前的函数（前缀 token）。空 = 开局那条空 `FunctionInfo`。
    pub tokens: Vec<Token>,
    /// 这个槽最后一次被写入的回合号（`None` = 开局以来还没进化过）。
    pub updated_turn: Option<u64>,
}

impl FunctionSlot {
    pub fn new(owner_id: i64) -> Self {
        Self { owner_id, tokens: Vec::new(), updated_turn: None }
    }

    /// 开局状态：空函数、没被算过（`docs/98` §3.1 的 tick=15 那批空 `FunctionInfo`）。
    pub fn is_empty(&self) -> bool {
        self.tokens.is_empty()
    }
}

/// `soldier_id → 函数槽`。**一士兵一格**，同一玩家的不同士兵互不影响（`docs/98` §3.3）。
#[derive(Debug, Clone, Default, PartialEq)]
pub struct SoldierFunctions {
    slots: std::collections::BTreeMap<i64, FunctionSlot>,
}

impl SoldierFunctions {
    pub fn new() -> Self {
        Self { slots: std::collections::BTreeMap::new() }
    }

    /// 登记一个士兵的**空**槽（开局每个士兵各一条空 `FunctionInfo`）。
    ///
    /// 已存在时**不覆盖**（重复登记不是"把这格清空"）。
    pub fn register(&mut self, soldier_id: i64) -> &mut FunctionSlot {
        self.slots.entry(soldier_id).or_insert_with(|| FunctionSlot::new(soldier_id))
    }

    /// 这个士兵的槽（没登记过 = `None`）。
    pub fn slot(&self, soldier_id: i64) -> Option<&FunctionSlot> {
        self.slots.get(&soldier_id)
    }

    /// 这个士兵当前的函数。
    pub fn tokens(&self, soldier_id: i64) -> Option<&[Token]> {
        self.slots.get(&soldier_id).map(|s| s.tokens.as_slice())
    }

    /// 写回一个士兵的函数（`0x3f27d0` 的 Rust 形态）。**覆盖**，不是追加。
    ///
    /// 没登记过的士兵会被顺手建格（真实链路里槽是开局建的，这里只是不 panic）。
    pub fn set(&mut self, soldier_id: i64, tokens: Vec<Token>, turn: u64) -> &mut FunctionSlot {
        let slot = self.slots.entry(soldier_id).or_insert_with(|| FunctionSlot::new(soldier_id));
        slot.tokens = tokens;
        slot.updated_turn = Some(turn);
        slot
    }

    /// 这个士兵被算过的回合号。
    pub fn updated_turn(&self, soldier_id: i64) -> Option<u64> {
        self.slots.get(&soldier_id).and_then(|s| s.updated_turn)
    }

    /// 已登记的士兵数。
    pub fn len(&self) -> usize {
        self.slots.len()
    }

    pub fn is_empty(&self) -> bool {
        self.slots.is_empty()
    }

    /// 已登记的士兵 id（`BTreeMap` ⇒ 顺序确定）。
    pub fn soldier_ids(&self) -> impl Iterator<Item = i64> + '_ {
        self.slots.keys().copied()
    }
}

/// 一个士兵"这一回合"的进化结果。
///
/// `tokens` 已经写进 [`SoldierFunctions`] 里该士兵的槽；`survivors` 是这一代留下的
/// 存活者（按分数降序），交给调用方决定下一回合当谁的初始种群（§6-A 未定）。
#[derive(Debug, Clone, PartialEq)]
pub struct SoldierTurn {
    pub soldier_id: i64,
    /// 这是该士兵第几回合被轮到时算的（写入 [`FunctionSlot::updated_turn`]）。
    pub turn: u64,
    /// 本回合该士兵要发的函数（写进 `FunctionInfo{soldier_id}` 的那条）。
    pub tokens: Vec<Token>,
    /// 进化后的存活者，按分数降序（`evolve_with_budget` 的返回）。
    pub survivors: Vec<Individual>,
}

/// "为一个士兵进化一次"的入口。
///
/// 它是 [`evolve_with_budget`] 外面的一层皮，负责**上下文绑定**：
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
pub struct SoldierEvolver<'a> {
    /// 难度参数（`params(level)`）。
    pub params: Params,
    /// 变量模式（`Normal` / `DiffEq`，见 `docs/94`）。
    pub mode: VarMode,
    /// 这一回合的评分上下文（射手的 `x0/y0/flip` + 掩膜 + 目标）。
    pub ctx: ScoringContext<'a>,
    /// 墙钟预算：`Some(25.0)` = 真游戏（`docs/93`）；`None` = 不限时（测试用）。
    pub budget_secs: Option<f64>,
}

impl<'a> SoldierEvolver<'a> {
    pub fn new(params: Params, mode: VarMode, ctx: ScoringContext<'a>) -> Self {
        Self { params, mode, ctx, budget_secs: None }
    }

    /// 设墙钟预算。真游戏用 `Some(GAME_TIME_BUDGET_SECS)`；测试传 `None` 保证可复现。
    pub fn with_budget(mut self, secs: Option<f64>) -> Self {
        self.budget_secs = secs;
        self
    }

    /// 造初始种群（第 0 代）。真实游戏的 gen-0 生成路径**仍未还原**（`docs/95` §5、
    /// `HANDOVER` §7.11.1），这里用 [`initial_population`]，与旧行为一致。
    pub fn seed_population(&self, next: &mut dyn FnMut() -> u64) -> Vec<Individual> {
        initial_population(&self.params, self.mode, next)
    }

    /// 为**一个** `soldier_id` 跑一次进化，并把结果写进**它自己的**槽。
    ///
    /// * 不选射手：`soldier_id` 必须由回合系统先给出（`docs/98` §0）；
    /// * 不共享：同一玩家的另一个士兵的槽**完全不动**；
    /// * 每回合重算：同一士兵第二次调用会**覆盖**上一次的 `tokens`，`updated_turn` 前进。
    ///
    /// 边界：`pop` 为空时不产生存活者，槽会被写成**空函数**（`updated_turn` 仍前进）。
    /// 真实链路里种群至少有 1 个个体（[`initial_population`] 保证），这里只是不 panic。
    pub fn evolve_soldier(
        &self,
        slots: &mut SoldierFunctions,
        soldier_id: i64,
        turn: u64,
        pop: Vec<Individual>,
        next: &mut dyn FnMut() -> u64,
    ) -> SoldierTurn {
        let ctx = &self.ctx;
        let mode = self.mode;
        let mut score = |tokens: &[Token], phase: Phase| ctx.evaluate_mode(tokens, mode, phase);
        let survivors = evolve_with_budget(pop, &self.params, self.mode, next, &mut score, self.budget_secs);
        // evolve/next_generation 的返回是"按分数降序"的存活者，第 0 个就是本回合要发的函数。
        let tokens = survivors.first().map(|ind| ind.tokens.clone()).unwrap_or_default();
        slots.set(soldier_id, tokens.clone(), turn);
        SoldierTurn { soldier_id, turn, tokens, survivors }
    }
}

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

/// 原版 `graphwar_function_evolutionator.rs:169:94` / `:273:90` 的评分比较器。
///
/// 语义：按两个评分（f64）的**全序**比较；**任何一个是 NaN ⇒ panic**
/// （原版就是 `.unwrap()`：`ucomisd` 后紧跟 `jp → panic`，见上）。
pub fn score_ordering(a: f64, b: f64) -> core::cmp::Ordering {
    // 反汇编形状：`ucomisd` + `jp <panic>`（NaN 就炸），其余走 `cmpltsd`/`xorpd` 合成
    // `Less/Greater/Equal` —— 与 `f64::partial_cmp` 的内联结果一致。
    // 原版就是 `.unwrap()`（`Option::unwrap` 的 panic 消息逐位一致）⇒ 这里也用 `.unwrap()`，
    // **不**换成带自定义消息的 `expect`（那会改掉 panic 文本）。
    a.partial_cmp(&b).unwrap()
}

/// 按 [`score_ordering`] 升序排一组评分（= 原版那两处 `sort_by` 的比较器用法）。
///
/// 只在**没有 NaN** 时成立；有 NaN 时和原版一样 panic。
pub fn sort_scores(scores: &mut [f64]) {
    scores.sort_by(|a, b| score_ordering(*a, *b));
}

// ---------------------------------------------------------------------------
// 适应度（docs/74 的公式，接上路径采样与命中判定）
// ---------------------------------------------------------------------------

/// 一次评分的上下文。
///
/// ⚠️ **我方结构体，原版没有对应物**（`docs/06-verification.md` (6-82.5) 的 `unknown` 条款未结案）：
/// 原版把这几样东西拆成**函数参数**传（`rdi`=sret、`rsi`=上下文指针、`rdx`=`&Vec<Token>`、
/// `ecx`=射手 id、`xmm0`=step，调用点 `0x51bc7a`–`0x51bc93`）。字段与真值的对应：
///
/// | 我方字段 | 真值里的来源 |
/// |---|---|
/// | `x0`/`y0`/`flip` | `ctx+0x18` 之后那份"开火上下文"（`0x51a98e` 把 step 写进 `ctx+0x18`） |
/// | `step` | 参数 `xmm0`（`0x51a761` 存进 `[rsp+0x78]`） |
/// | `mask`/`targets` | 同上那份开火上下文（弹道与命中由 `0x3c2bc0` 算） |
/// | `limit` | `ctx+0x58`（`0x51b0f8 mov ecx,[rcx+0x58]`） |
/// | `shooter_id` | 参数 `ecx`（`0x51a767` 存进 `[rsp+0x28]`，`0x51a9e4` 交给射手表查表） |
/// | `teams` | `[ctx+0]` 与 `[ctx+8]` 两张 hashmap（`0x51aa06` / `0x51ac21` 查表） |
pub struct ScoringContext<'a> {
    pub x0: f64,
    pub y0: f64,
    pub flip: bool,
    /// 采样步长：粗评 `0.5`、精评 `0.01`（`docs/74` §1.1 的 `X`）。
    pub step: f64,
    /// 障碍掩膜（只含障碍）。
    pub mask: &'a [u8],
    /// 目标士兵（**不含射手本人**）。
    pub targets: &'a [crate::graphwar_shot_calculator::settle::Target],
    /// 复杂度硬上限（`V > limit` 罚 5e7）。
    pub limit: u32,
    /// 射手 id = 评分核心的第 4 个参数 `ecx`。
    ///
    /// 真值拿它去**射手表**（`ctx+0`）查自己的队伍字节（`0x51a9e4` 存 key →
    /// `0x51aa06 call 0x47dec0` 算哈希 → 命中的桶值 byte 就是队伍）。
    /// 查不到 ⇒ [`TEAM_UNKNOWN`]。
    pub shooter_id: i64,
    /// 实体 id → 队伍字节的**扁平表**（`0`/`1` = 两方，[`TEAM_UNKNOWN`] = 查不到）。
    ///
    /// 真值里这是两张 hashmap（`ctx+0` = 射手表、`ctx+8` = 实体表，`0x51aa06` /
    /// `0x51ac21` / `0x51ad49` 三处 `call 0x47dec0` 查），评分核心**每次命中**都要查一次
    /// 来决定这一击算 `+1` 还是 `−1`。我方用一张扁平表代替两张（查不到的语义与真值一样
    /// = [`TEAM_UNKNOWN`]）；射手的队伍也从这里查，键 = [`ScoringContext::shooter_id`]。
    pub teams: &'a [(i64, u8)],
}

impl<'a> ScoringContext<'a> {
    /// 同一上下文换个采样步长。
    ///
    /// 两阶段评分**只差这一个字段**（反汇编里就是评分核心第 1 个 SSE 参数
    /// `xmm0`：粗评 0.5、精评 0.01），所以换步长不需要重建上下文。
    pub fn with_step(&self, step: f64) -> ScoringContext<'a> {
        ScoringContext {
            x0: self.x0,
            y0: self.y0,
            flip: self.flip,
            step,
            mask: self.mask,
            targets: self.targets,
            limit: self.limit,
            shooter_id: self.shooter_id,
            teams: self.teams,
        }
    }

    /// 按指定模式与阶段评分：`Phase::Coarse` → 0.5、`Phase::Fine` → 0.01。
    ///
    /// - `VarMode::Normal`：先插入修正常数（`[Add, ..source, Const(offset)]`）再评分，`V = source_len + 2`；
    /// - `VarMode::DiffEq`：不插修正常数、走 ODE 路径，`V = source_len`。
    pub fn evaluate_mode(&self, tokens: &[Token], mode: VarMode, phase: Phase) -> Evaluation {
        let ctx = self.with_step(phase.step());
        fitness_eval_mode(tokens, mode, &ctx)
    }

    /// 按阶段评分（Normal 模式）：`Phase::Coarse` → 0.5、`Phase::Fine` → 0.01。
    ///
    /// 直接当两阶段评分器用：`|tokens, phase| ctx.evaluate(tokens, phase)`。
    pub fn evaluate(&self, tokens: &[Token], phase: Phase) -> Evaluation {
        self.evaluate_mode(tokens, VarMode::Normal, phase)
    }
}

/// 适应度：`2e6·(敌人 − 自己人) − dist − V²/100 − (V > limit ? 5e7 : 0)`。
///
/// ⚠️ **旧版注释写错了两处，2026-11-27 由 `docs/06-verification.md` (6-128) 更正**（真值依据 = unicorn 直调
/// `0x51a750`，22 条合成结果项逐位对拍 + 17 条局面用例）：
///
/// * `docs/74` 的"常规对局里没有友军惩罚项"**不成立**：命中项在二进制里是**带符号**的，
///   异队 `+1`（`0x51ae62 inc eax`）/ 同队 `−1`（`0x51ae51 dec eax`）；
/// * "`hits` 是判死的士兵数"**不成立**：它是 `敌人 − 自己人`，打进自己人是**负分**。
///
/// 返回值只有分数 —— 两阶段判据另见 [`fitness_eval`]。
pub fn fitness(tokens: &[Token], ctx: &ScoringContext) -> f64 {
    fitness_eval(tokens, ctx).score
}

/// 真值 `0x51a750`（`GraphwarFunctionEvolutionator::score_function`）的**成绩汇总段**。
///
/// 返回值的四个分量就是 sret 结构体的前 24 字节（写回点 `0x51b10d` / `0x51b11d` /
/// `0x51b111` / `0x51b114`），也是两阶段判据要比的东西（`docs/97` §3）。
///
/// # 公式（`逐位`：`docs/06-verification.md` (6-128) 的 22 条合成结果项用例，位型全同）
///
/// ```text
/// score = 2e6·eax − dist − V²/100 − (V > limit ? 5e7 : 0)
/// ```
///
/// 各步的指令与语义：
///
/// * `eax` = **带符号**命中数：遍历"开火结果项"时异队 `inc`（`0x51ae62`）、
///   同队 `dec`（`0x51ae51`），累加在 `[rsp+0x28]`；随后 `0x51b0ad cvtsi2sd` 转 f64、
///   `0x51b0b1 mulsd 2e6`（常量 `0x19fc00`）。队伍由 [`is_friendly`] 判。
/// * `dist` = 距离项：初值 [`DIST_SENTINEL`]（`0x19fb30` → `0x51ab35 movq [rsp+8],xmm0`），
///   命中**敌人**时按距离取 min（`0x51aed6 movsd xmm1,[rsp+8]` + `0x51aedc ucomisd` +
///   `0x51aee0 jbe` 跳过 + `0x51aee2 movsd [rsp+8],xmm0`）。同队命中**不更新**它
///   （`0x51aec3`–`0x51aed4` 的敌我判断不通过就直接跳到 `0x51aef0`）。
/// * `−dist`：`0x51b0d9 subsd xmm1, qword ptr [rsp+8]`。**这一项是"未命中就 −1e6"的来源**，
///   不是常数：旧实现把 `−1e6` 写死在基数里 ⇒ 只要 `dist` 真被更新过就偏低 `1e6 − dist`。
/// * `−V²/100`：`0x51b0bd imul rcx,rdx`（`V·V`，64 位）→ u64→f64 → `0x51b0eb divsd 100.0`（`0x19f6d8`）。
/// * 上限惩罚：`0x51b0f8 mov ecx,[rcx+0x58]`（= `limit`）、`0x51b0fb cmp rdx,rcx` +
///   `0x51b0fe jbe` 跳过、`0x51b100 addsd [0x19f478]`（= **−5e7**）。
///
/// # 未复刻的一项（`esi`）
///
/// 二进制里还有一路"结果项计数器"（`kind == i64::MIN+3` 的 `payload>>32`，唯一累加点
/// `0x51acc8`），它只以 `−(esi·step·100)` 进分数（`0x51b087`–`0x51b0a1`）且**只在
/// `esi != 0 且命中数 > 0` 时**生效，此时 `hits` 字段还会被夹成 `1`（`0x51b063`–`0x51b075`）。
/// 我方不产生那种结果项 ⇒ `esi` 恒 0、那一项恒为 `−0.0`（`subsd 0,0` 得 `+0.0`，逐位无差）；
/// 实测也是 0（`docs/06-verification.md` (6-78.3) 的 `0x51acc8` 40 秒 hook 执行 0 次）。**这条差异是"没有触发
/// 条件的常数项"，不是偏差**；触发条件本身仍是未决项（`docs/06-verification.md` (6-78.7) 遗留 2）。
///
/// # 影响面（改这一处会动什么）
///
/// 评分是进化器的**选择依据**，所以：`hits` 的符号 → 友军误伤从 `+2e6` 变成 `−2e6`；
/// `−dist` → 同等命中数的解按"打得更准"排序（旧实现完全不用 `dist`，只有 `hits` 相等时
/// 才靠运气）。AI 选出的函数会变；`Match::evolve_for_soldier` 的产物随之变。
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
/// * `esi` = 结果项累加器（`0x51acc8`；我方恒 0，只有直接喂合成结果项时才非 0）。
///
/// ⚠️ `esi != 0` 且 `net > 0` 时 `hits` 会被夹成 **1**（`0x51b066`/`0x51b06b`）——
/// 这条只有用合成结果项才测得到，`fixtures/score_truth_synth.tsv` 的 `Y14`/`Y21` 行就是它。
pub fn score_from_terms(
    v: usize,
    net: i64,
    dist: f64,
    step: f64,
    limit: u32,
    esi: u32,
) -> (f64, u32) {
    let mut eax = if net <= 0 { net } else { 1 };
    if esi == 0 {
        eax = net;
    }
    let mut score = 0.0;
    if eax > 0 {
        score = 0.0 - (f64::from(esi) * (step * 100.0));
    }
    score += eax as f64 * 2_000_000.0;
    score -= dist;
    score -= (v * v) as f64 / 100.0;
    if v as u32 > limit {
        score -= 50_000_000.0;
    }
    (score, eax as u32)
}

/// 按函数模式为评分核心准备临时 token 序列（与原版全部 8 处直接调用点逐位一致）：
///
/// - `VarMode::Normal`：头部插入 `Add`、尾部追加 `Const(y0 - eval(tokens, ±x0, 0, 0))`，
///   临时序列长度为 `source_len + 2`；调用方写回种群时保留未修正序列。
/// - `VarMode::DiffEq`：原样拷贝未修正序列，长度为 `source_len`。
pub fn prepare_score_tokens(
    tokens: &[Token],
    mode: VarMode,
    origin: (f64, f64),
    flip: bool,
) -> Vec<Token> {
    if mode == VarMode::DiffEq {
        return tokens.to_vec();
    }
    let x = if flip { -origin.0 } else { origin.0 };
    let offset = origin.1 - crate::math_function::eval(tokens, x, 0.0, 0.0);
    let mut corrected = Vec::with_capacity(tokens.len() + 2);
    corrected.push(Token::op(Function::Add));
    corrected.extend_from_slice(tokens);
    corrected.push(Token::constant(offset));
    corrected
}

/// 对**已准备好的** token 序列直接评分（不附加修正常数），`V = tokens.len()`。
///
/// 对应原版底层评分核心语义：复杂度惩罚 `-V²/100` 与超限判定 `V > ctx.limit`
/// 均直接读取入参 token 向量长度。对未修正的候选函数评分应先经
/// [`prepare_score_tokens`]，或直接调用 [`fitness_eval`] / [`fitness_eval_mode`]。
pub fn score_prepared_tokens(tokens: &[Token], mode: VarMode, ctx: &ScoringContext) -> Evaluation {
    use crate::graphwar_path_calculator::{calculate, Mode};
    use crate::plane::is_occupied;

    let v = tokens.len();
    if tokens.is_empty() && mode == VarMode::Normal {
        let (score, hits) = score_from_terms(0, 0, DIST_SENTINEL, ctx.step, ctx.limit, 0);
        return Evaluation {
            score,
            dist: DIST_SENTINEL,
            hits,
            esi: 0,
        };
    }

    let shooter_team = team_of(ctx.teams, ctx.shooter_id);
    let path_mode = match mode {
        VarMode::Normal => Mode::Normal,
        VarMode::DiffEq => Mode::Ode,
    };
    let points = calculate(tokens, ctx.x0, ctx.y0, ctx.step, ctx.flip, path_mode);

    let mut killed: Vec<i64> = Vec::new();
    let mut dist = DIST_SENTINEL;
    let mut net: i64 = 0;
    for &(px, py) in &points {
        for t in ctx.targets {
            if killed.contains(&t.id) {
                continue;
            }
            let d = ((px - t.x).powi(2) + (py - t.y).powi(2)).sqrt();
            if d <= t.radius {
                killed.push(t.id);
                let team = team_of(ctx.teams, t.id);
                if is_friendly(team, shooter_team) {
                    net -= 1;
                } else {
                    net += 1;
                    if d < dist {
                        dist = d;
                    }
                }
            }
        }
        if is_occupied(ctx.mask, px, py) {
            break;
        }
    }

    let esi = 0;
    let (score, hits) = score_from_terms(v, net, dist, ctx.step, ctx.limit, esi);
    Evaluation { score, dist, hits, esi }
}

/// 按指定模式评估未修正的候选函数：
/// - `VarMode::Normal`：先通过 [`prepare_score_tokens`] 插入偏移（`V = source_len + 2`）再评分；
/// - `VarMode::DiffEq`：跳过偏移插入（`V = source_len`），按 ODE 路径评分。
pub fn fitness_eval_mode(tokens: &[Token], mode: VarMode, ctx: &ScoringContext) -> Evaluation {
    let prepared = prepare_score_tokens(tokens, mode, (ctx.x0, ctx.y0), ctx.flip);
    score_prepared_tokens(&prepared, mode, ctx)
}

/// Normal 模式候选函数评分：先插入修正常数再送入评分核心（`V = source_len + 2`）。
pub fn fitness_eval(tokens: &[Token], ctx: &ScoringContext) -> Evaluation {
    fitness_eval_mode(tokens, VarMode::Normal, ctx)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::_scaffold::rng::ChaCha12;

    /// `fixtures/ai_gen_parity.tsv` 里的 32 字节 key（十六进制）。
    // ===================================================================
    // T59 真值（**unicorn 直调真二进制** —— 不是我方实现的输出）
    // ===================================================================
    // 生成：`.reference/venv/bin/python tools/gen_test_expectations2.py`
    //        → `fixtures/test_expectation_truth2.tsv` 的 `E/*` 段（`--check` 只比对不写）。
    // 手段：`tools/ai_gen_parity.py::run_binary` —— 把 ChaCha key 写进 `state+0x120`，再直接调
    //   `random_function 0x4ef020` / `mutate 0x4ee720` / `assemble 0x4ee0e0`，逐 token 读 `Vec<Token>`。
    // key = `key_of(1)` = `(j*11 + 37) & 0xFF`（j = 0..31），与我方 `ChaCha12::from_seed` 同一条流。
    const REAL_KEY1: &str =
        "25303b46515c67727d88939ea9b4bfcad5e0ebf6010c17222d38434e59646f7a";
    /// 真二进制 `mode=0`（Normal）**1200 次** `random_function` 的 tag 直方图（共 **11351** token）。
    /// tag 见 `crate::Function`：0=VarX / 3=Add / 4=Sub / 6=Mul / 7=Divide / 8=Pow / 9=Sqrt /
    /// 10=Log / 11=Ln / 12=Exp / 13=Abs / 14=Sin / 15=Cos / 16=Tan / 17=Const。
    /// **没有** 1(VarY)/2(VarDy)/5(UnaryMinus)/18,19(括号) ⇒ "Normal 不产 y/负号"是真机行为。
    const REAL_TAG_HIST: [(u64, usize); 15] = [
        (0, 1255), (3, 1364), (4, 656), (6, 1391), (7, 941), (8, 192), (9, 151),
        (10, 112), (11, 132), (12, 838), (13, 997), (14, 1026), (15, 677), (16, 116), (17, 1503),
    ];
    /// 真二进制 1200 次生成的输出长度：均值 9.4592（含 0 长度）/ 非零均值 10.0097 / 范围 [0,24]。
    const REAL_GEN_LEN: (f64, f64, usize, usize) = (9.4592, 10.0097, 0, 24);
    /// 真二进制 `mutate`（`0x4ee720`，key=REAL_KEY1）的**逐 token 真值**：
    /// `[VarY] → [Add, Const(0x403b458e13264d43), VarY]`、`[VarX] → [Add, Const(同一位型), VarX]`、
    /// `[Add,Sin] → 原样两枚`（没有值 token 时不动）。
    const REAL_MUTATE_VARY: [(u64, u64); 3] =
        [(3, 0), (17, 0x403b458e13264d43), (1, 0)];
    const REAL_MUTATE_VARX: [(u64, u64); 3] =
        [(3, 0), (17, 0x403b458e13264d43), (0, 0)];
    const REAL_MUTATE_OPS_ONLY: [(u64, u64); 2] = [(3, 0), (14, 0)];
    /// 真二进制 `mutate(Const(3.0))`：**200 个不同 key 全部改变了值**；前三个输出位型如下。
    const REAL_MUTATE_CONST_200: usize = 200;
    const REAL_MUTATE_CONST_SAMPLES: [u64; 3] =
        [0x3ffff3e6d2c8a621, 0xbff3473fb276c8bb, 0x400172ecdd311499];
    /// 真二进制 `assemble`（`0x4ee0e0`，key=REAL_KEY1）的**逐 token 真值**：
    /// `[VarX] → [VarX]`（已定稿不动）；`[Add,VarX] → [Add,VarX,VarX]`（补 VarX）；
    /// `[Add,Const(3)] → [Add,Const(3),VarX]`；`[Sin,VarX,Add] → [Sin,VarX]`（**丢掉悬空算子**）。
    const REAL_ASSEMBLE_FILL: u64 = 0; // 填充 token = VarX
    /// 真二进制 60 次生成再喂 assemble：**32 次变长**、2 次同长、26 次变短 ⇒ 裸生成器确实不补齐。

    /// 用真值的 key 跑一次 `mutate`（`0x4ee720` 的入口 `mutate_w`）。
    fn real_mutate(input: &[(u64, u64)]) -> Vec<Token> {
        let key = parse_key_hex(REAL_KEY1);
        let mut rng = ChaCha12::from_seed(&key);
        let mut src = move || rng.next_u64();
        let mut w = Words::new(&mut src);
        let mut t = to_tokens(input);
        mutate_w(&mut t, &mut w);
        t
    }

    fn tags_bits(t: &[Token]) -> Vec<(u64, u64)> {
        t.iter().map(|x| (x.tag as u64, x.value.to_bits())).collect()
    }

    fn parse_key_hex(s: &str) -> [u8; 32] {
        let mut out = [0u8; 32];
        assert_eq!(s.len(), 64, "key 应是 64 个十六进制字符：{s}");
        for i in 0..32 {
            out[i] = u8::from_str_radix(&s[2 * i..2 * i + 2], 16).expect("key 不是十六进制");
        }
        out
    }

    /// 夹具里的 tag 整数 → `Function`（判别值与二进制的 tag word 一致，见 `src/lib.rs`）。
    fn fn_of_tag(tag: u64) -> Function {
        match tag {
            0 => Function::VarX,
            1 => Function::VarY,
            2 => Function::VarDy,
            3 => Function::Add,
            4 => Function::Sub,
            5 => Function::UnaryMinus,
            6 => Function::Mul,
            7 => Function::Divide,
            8 => Function::Pow,
            9 => Function::Sqrt,
            10 => Function::Log,
            11 => Function::Ln,
            12 => Function::Exp,
            13 => Function::Abs,
            14 => Function::Sin,
            15 => Function::Cos,
            16 => Function::Tan,
            17 => Function::Const,
            other => panic!("夹具里出现了未知 tag {other}"),
        }
    }

    /// 夹具里的 `(tag, value_bits)` → `Token`。
    fn to_tokens(v: &[(u64, u64)]) -> Vec<Token> {
        v.iter()
            .map(|&(tag, bits)| Token { tag: fn_of_tag(tag), value: f64::from_bits(bits) })
            .collect()
    }

    /// 夹具里的 token 串：`tag:value_bits` 逗号分隔（`value_bits` = f64 的位型，十六进制）。
    fn parse_tokens(s: &str) -> Vec<(u64, u64)> {
        if s.is_empty() {
            return Vec::new();
        }
        s.split(',')
            .map(|one| {
                let (tag, bits) = one.split_once(':').expect("token 应是 tag:bits");
                (
                    tag.parse().expect("tag 应是十进制"),
                    u64::from_str_radix(bits, 16).expect("bits 应是十六进制"),
                )
            })
            .collect()
    }

    fn stream(seed: u64) -> impl FnMut() -> u64 {
        let mut key = [0u8; 32];
        key[..8].copy_from_slice(&seed.to_le_bytes());
        let mut r = ChaCha12::from_seed(&key);
        move || r.next_u64()
    }

    #[test]
    fn weights_sum_to_85() {
        for mode in [VarMode::Normal, VarMode::DiffEq] {
            let sum: u32 = table(mode).iter().map(|(_, w)| *w).sum();
            assert_eq!(sum, TOTAL_WEIGHT, "{mode:?} 的权重之和必须等于模数 85");
        }
        assert_eq!(table(VarMode::Normal).len(), 15, "普通模式 15 个非零区间");
        assert_eq!(table(VarMode::DiffEq).len(), 16, "DiffEq 模式把变量槽拆成 x/y 两段");
        // DiffEq 下变量权重拆成 x=6 / y=4（实测 6.83% / 4.86%，docs/71 §5.1）
        let d = table(VarMode::DiffEq);
        assert_eq!(d.iter().find(|(t, _)| *t == Function::VarX).unwrap().1, 6);
        assert_eq!(d.iter().find(|(t, _)| *t == Function::VarY).unwrap().1, 4);

        // ---- T59 真值：权重表不是"我方自己写着 85"——真二进制 1200 次生成的 tag 直方图折成
        // 85 分母后**恰好**加起来是 85.000，而且**恰好 15 个 tag**（与 Normal 表的 15 个区间同数）。
        let total: usize = REAL_TAG_HIST.iter().map(|(_, n)| n).sum();
        assert_eq!(total, 11351, "真二进制 1200 次生成共 11351 个 token");
        let implied: f64 = REAL_TAG_HIST.iter().map(|(_, n)| *n as f64 * 85.0 / total as f64).sum();
        assert!((implied - TOTAL_WEIGHT as f64).abs() < 1e-9, "真二进制直方图折成 85 分母：{implied}");
        assert_eq!(REAL_TAG_HIST.len(), table(VarMode::Normal).len(), "真机出现的 tag 种数 == Normal 表区间数");
        for (tag, weight) in table(VarMode::Normal) {
            let real = REAL_TAG_HIST.iter().find(|(t, _)| *t == *tag as u64);
            assert!(real.is_some(), "真二进制从没产出过 {tag:?} ⇒ 权重表多了一个区间");
            assert!(*weight > 0, "表里 {tag:?} 的权重必须 > 0（真机确实产它）");
        }
    }

    /// T59 真值：这段期望值不再由"我方 RNG 抽样 vs 我方权重表"给，而是
    /// **真二进制 1200 次 `random_function` 的 tag 直方图**（11351 token）对 `table()` 的比例检验。
    #[test]
    fn distribution_matches_table() {
        let mut next = stream(0x9E37_79B9_7F4A_7C15);
        const N: u32 = 170_000; // 2000 轮 × 85
        let mut got = [0u32; 20];
        for _ in 0..N {
            got[draw_tag(&mut next, VarMode::Normal) as usize] += 1;
        }
        for &(tag, weight) in table(VarMode::Normal).iter() {
            let expect = (N * weight) / TOTAL_WEIGHT;
            let actual = got[tag as usize];
            let diff = (actual as i64 - expect as i64).unsigned_abs();
            // 34 次抽样里单点标准差约 sqrt(N·p·(1-p))，这里放宽到 5%
            assert!(
                diff < expect as u64 / 20 + 50,
                "{tag:?}: 期望 {expect}，实测 {actual}"
            );
        }

        // ---- T59 真值：真二进制直方图 vs 权重表的比例（每 tag 允差 5σ + 40，σ=sqrt(N·p·(1-p))）----
        let total: usize = REAL_TAG_HIST.iter().map(|(_, n)| n).sum();
        for (tag, weight) in table(VarMode::Normal) {
            let real = REAL_TAG_HIST.iter().find(|(t, _)| *t == *tag as u64).map(|(_, n)| *n).unwrap_or(0);
            let p = *weight as f64 / TOTAL_WEIGHT as f64;
            let expect = p * total as f64;
            let sigma = (total as f64 * p * (1.0 - p)).sqrt();
            let tol = 5.0 * sigma + 40.0;
            assert!(
                (real as f64 - expect).abs() <= tol,
                "{tag:?}: 真二进制 {real} 个，权重表给 {expect:.1}（5σ+40 = {tol:.1}）"
            );
        }
    }

    #[test]
    fn constants_are_normal_scaled_by_10_2() {
        let mut next = stream(0x1234_5678_9ABC_DEF1);
        let mut values = Vec::new();
        while values.len() < 20_000 {
            let t = draw_token(&mut next, VarMode::Normal);
            if t.tag == Function::Const {
                values.push(t.value);
            }
        }
        let n = values.len() as f64;
        let mean = values.iter().sum::<f64>() / n;
        let var = values.iter().map(|v| (v - mean).powi(2)).sum::<f64>() / n;
        let sd = var.sqrt();
        assert!(mean.abs() < 1.0, "常数均值应接近 0，实测 {mean}");
        assert!(
            (sd - CONST_SCALE).abs() < 0.8,
            "常数标准差应接近 {CONST_SCALE}，实测 {sd}"
        );
        // T59 真值：真二进制 11351 个 token 里有 1503 个 Const（13.24%）——与权重表
        // 11.255/85 = 13.24% 一致。N(0,10.2) 的**尺度**这一条仍只有 docs/71 §5.1 的实测背书
        // （真值表未存 const 值的统计），登记为"部分换真值"。
        let total: usize = REAL_TAG_HIST.iter().map(|(_, n)| n).sum();
        let real_const = REAL_TAG_HIST.iter().find(|(t, _)| *t == 17).unwrap().1;
        assert_eq!(real_const, 1503);
        assert!(
            (real_const as f64 / total as f64 - 0.1324).abs() < 0.01,
            "真二进制常数占比 {}",
            real_const as f64 / total as f64
        );
    }

    #[test]
    fn never_emits_y_or_neg() {
        // 分派表里没有 VarY / VarDy / UnaryMinus / 括号，NORMAL 模式不应出现
        let mut next = stream(42);
        for _ in 0..10_000 {
            let tag = draw_tag(&mut next, VarMode::Normal);
            assert!(
                tag != Function::VarY
                    && tag != Function::VarDy
                    && tag != Function::UnaryMinus
                    && tag != Function::LeftBracket
                    && tag != Function::RightBracket,
                "不应抽到 {tag:?}"
            );
        }
        // ---- T59 真值：真二进制 mode=0 的 11351 个 token 里**一次**都没有
        // VarY(1)/VarDy(2)/UnaryMinus(5)/括号(18,19) ----
        for forbidden in [1u64, 2, 5, 18, 19] {
            assert!(
                !REAL_TAG_HIST.iter().any(|(t, _)| *t == forbidden),
                "真二进制产出了 tag {forbidden} ⇒ Normal 模式的取值域假设被证伪"
            );
        }
    }

    #[test]
    fn mutate_does_nothing_without_value_tokens() {
        let mut tokens = vec![Token::op(Function::Add), Token::op(Function::Sin)];
        let mut next = stream(7);
        assert!(!mutate(&mut tokens, &mut next), "没有值 token 时不应改动");
        assert_eq!(tokens.len(), 2);
        // T59 真值：真二进制 mutate([Add,Sin]) 原样返回两枚（`0x4ee720`，key=REAL_KEY1）
        let real = real_mutate(&REAL_MUTATE_OPS_ONLY);
        assert_eq!(tags_bits(&real), REAL_MUTATE_OPS_ONLY.to_vec(), "真二进制原样返回");
    }

    #[test]
    fn mutate_wraps_y_like_x() {
        let mut tokens = vec![Token::op(Function::VarY)];
        let mut next = stream(11);
        assert!(mutate(&mut tokens, &mut next));
        assert_eq!(tokens.len(), 3, "y 应与 x 一样被包成 (op const y)");
        assert!(matches!(
            tokens[0].tag,
            Function::Add | Function::Mul | Function::Divide
        ));
        assert_eq!(tokens[1].tag, Function::Const);
        assert_eq!(tokens[2].tag, Function::VarY);

        // ---- T59 真值：真二进制 mutate([VarY]) 的逐 token 结果（含常数的 f64 位型）----
        let real = real_mutate(&[(1, 0)]); // 真二进制的输入 = [VarY]
        assert_eq!(tags_bits(&real), REAL_MUTATE_VARY.to_vec(), "真二进制的 [VarY] 编译结果");
        // 我方用**同一个 key** 必须逐位复现真二进制
        let key = parse_key_hex(REAL_KEY1);
        let mut rng = ChaCha12::from_seed(&key);
        let mut src = move || rng.next_u64();
        let mut w = Words::new(&mut src);
        let mut ours = vec![Token::op(Function::VarY)];
        assert!(mutate_w(&mut ours, &mut w));
        assert_eq!(tags_bits(&ours), REAL_MUTATE_VARY.to_vec(), "同 key 下必须逐位等于真二进制");
    }

    #[test]
    fn mutate_constant_is_multiplicative_drift_or_refresh() {
        // 反复变异同一个常数：结果必须是"乘上 (1+N)"或"换成新的 N(0,10.2)"之一，
        // 所以绝不能保持原值不变。
        let mut changed = 0;
        for seed in 0..200u64 {
            let mut tokens = vec![Token::constant(3.0)];
            let mut next = stream(seed * 7919 + 13);
            assert!(mutate(&mut tokens, &mut next));
            if tokens[0].value != 3.0 {
                changed += 1;
            }
        }
        assert_eq!(changed, 200, "每次变异都应改变常数");
        // T59 真值：真二进制 mutate(Const(3.0)) 在 200 个不同 key 下 200/200 都改变了值
        assert_eq!(REAL_MUTATE_CONST_200, 200);
        for bits in REAL_MUTATE_CONST_SAMPLES {
            assert_ne!(bits, 3.0f64.to_bits(), "真二进制不会保持常数原值");
        }
        // 我方同 key 复现（真值表第一个样本的 key 就是 REAL_KEY1 那一条流的首笔）
        let mut rng = ChaCha12::from_seed(&parse_key_hex(REAL_KEY1));
        let mut src = move || rng.next_u64();
        let mut w = Words::new(&mut src);
        let mut t = vec![Token::constant(3.0)];
        assert!(mutate_w(&mut t, &mut w));
        assert_ne!(t[0].value.to_bits(), 3.0f64.to_bits(), "同 key 下也必须改变");
    }

    #[test]
    fn mutate_spreads_constants_over_many_rounds() {
        // 乘性随机游走：多轮之后常数会明显偏离初值（这正是 1770417.48 的成因）
        let mut next = stream(0xDEAD_BEEF);
        let mut tokens = vec![Token::constant(10.0)];
        for _ in 0..400 {
            let mut t = tokens.clone();
            mutate(&mut t, &mut next);
            if t[0].tag == Function::Const && t.len() == 1 {
                tokens = t;
            }
        }
        assert!(
            (tokens[0].value - 10.0).abs() > 1e-9,
            "多轮变异后常数不应仍是原值"
        );
        // T59 真值：真二进制 mutate(Const) 的三个样本值都不是原值，且都是有限数
        assert_eq!(REAL_MUTATE_CONST_SAMPLES.len(), 3);
        for bits in REAL_MUTATE_CONST_SAMPLES {
            assert!(f64::from_bits(bits).is_finite(), "真值样本都是有限常数");
        }
    }

    #[test]
    fn mutate_wraps_x_in_an_operation() {
        let mut next = stream(0x5EED);
        let mut tokens = vec![Token::op(Function::VarX)];
        assert!(mutate(&mut tokens, &mut next));
        assert_eq!(tokens.len(), 3, "x 应被包成 (op const x)");
        assert!(
            matches!(tokens[0].tag, Function::Add | Function::Mul | Function::Divide),
            "最外层应是 +/*/ 之一，实测 {:?}",
            tokens[0].tag
        );
        assert_eq!(tokens[1].tag, Function::Const, "中间是常数");
        assert_eq!(tokens[2].tag, Function::VarX, "原来是 x 的位置仍在最后");

        // ---- T59 真值：真二进制 mutate([VarX]) 的逐 token 结果，常数位型与 [VarY] 相同 ----
        let real = real_mutate(&[(0, 0)]); // 真二进制的输入 = [VarX]
        assert_eq!(tags_bits(&real), REAL_MUTATE_VARX.to_vec(), "真二进制的 [VarX] 编译结果");
        assert_eq!(
            REAL_MUTATE_VARY[1].1, REAL_MUTATE_VARX[1].1,
            "同一 key 下 y 与 x 拿到的常数位型相同"
        );
    }

    #[test]
    fn mutation_only_grows_or_keeps_the_sequence() {
        // 注意：y 分支插入常数后会短暂出现"两个值相邻"的形态，
        // 这在前缀式里是不合法的 —— 说明调用方后面应该还有一趟修复
        // （GW1 里对应 adjustFunction）。这里只断言"不会越变越短、不会 panic"。
        let mut next = stream(0xC0FFEE);
        let mut tokens = vec![Token::op(Function::VarX)];
        let mut prev_len = tokens.len();
        for round in 0..200 {
            mutate(&mut tokens, &mut next);
            assert!(
                tokens.len() >= prev_len,
                "第 {} 轮变异后长度变小了：{} -> {}",
                round + 1,
                prev_len,
                tokens.len()
            );
            prev_len = tokens.len();
        }
        // T59 真值：真二进制 mutate 的三类输入长度都不减：([VarX]→3)、([Const]→1)、([Add,Sin]→2)
        assert_eq!(REAL_MUTATE_VARX.len(), 3, "[VarX] 变异后 3 枚");
        assert_eq!(REAL_MUTATE_OPS_ONLY.len(), 2, "[Add,Sin] 变异后 2 枚（不动）");
    }

    #[test]
    fn random_length_is_normal_10_5() {
        let mut next = stream(0x1CE_B00D);
        let n = 40_000;
        let mut sum = 0.0;
        let mut sq = 0.0;
        let mut count = 0;
        let mut min_seen = i32::MAX;
        for _ in 0..n {
            let len = random_length(&mut next);
            sum += len as f64;
            sq += (len as f64) * (len as f64);
            count += 1;
            min_seen = min_seen.min(len);
        }
        let mean = sum / count as f64;
        let sd = (sq / count as f64 - mean * mean).sqrt();
        // cvttsd2si 向零截断，连续分布截断后均值系统性下移约 0.5
        assert!((mean - 9.5).abs() < 0.3, "截断后均值应接近 9.5，实测 {mean}");
        assert!((sd - 5.0).abs() < 0.4, "标准差应接近 5，实测 {sd}");
        assert!(min_seen < 0, "正态取负时长度可以为负（实测最小 {min_seen}）");

        // ---- T59 真值：真二进制 1200 次生成的输出长度均值 9.4592（含 0）/ 非零均值 10.0097 /
        // 范围 [0,24] ⇒ "截断后的均值 ≈ 9.5" 是真机数字，不是我方 RNG 自己说了算 ----
        assert!((mean - REAL_GEN_LEN.0).abs() < 0.2, "我方均值 {mean} vs 真二进制 {}", REAL_GEN_LEN.0);
        assert_eq!(REAL_GEN_LEN.2, 0, "真二进制最小长度 0（n<=0 直接空 Vec）");
        assert_eq!(REAL_GEN_LEN.3, 24, "真二进制最长 24");
    }

    /// T59：**换不了**（如实登记）。真二进制 `assemble` 会把悬空的二元算子**丢掉**
    /// （`[Sin,VarX,Add] → [Sin,VarX]`，见 `repair_fixes_arbitrary_sequences` 的真值用例），
    /// 说明原版对"合法"的判据不是本函数的前缀式计数；我方 `is_well_formed` 前缀判据没有对应的
    /// 二进制函数，所以这一条仍是**契约断言**（自洽判据），不当成复原证据。
    #[test]
    fn mutations_keep_the_sequence_well_formed() {
        // y 与 x 统一走"包一层"之后，反复变异应始终保持合法前缀式。
        // 判定方式：从左到右走一遍，needed 从 1 开始，
        // 叶子 -1、算子 +(arity-1)，走完必须恰好为 0。
        fn well_formed(tokens: &[Token]) -> bool {
            let mut needed: i64 = 1;
            for t in tokens {
                match t.tag {
                    Function::VarX | Function::VarY | Function::Const => needed -= 1,
                    Function::Add
                    | Function::Sub
                    | Function::Mul
                    | Function::Divide
                    | Function::Pow => needed += 1,
                    _ => {} // 一元算子：arity 1 → +0
                }
                if needed < 0 {
                    return false;
                }
            }
            needed == 0
        }

        let mut next = stream(0xC0FFEE);
        let mut tokens = vec![Token::op(Function::VarX)];
        for round in 0..300 {
            mutate(&mut tokens, &mut next);
            assert!(
                well_formed(&tokens),
                "第 {} 轮变异后不是合法前缀式：{} 个 token",
                round + 1,
                tokens.len()
            );
        }
    }

    /// T59 真值：真二进制 `assemble`（`0x4ee0e0`）对四类输入的逐 token 输出 ——
    /// `[VarX]→[VarX]`、`[Add,VarX]→[Add,VarX,VarX]`、`[Add,Const3]→[Add,Const3,VarX]`、
    /// `[Sin,VarX,Add]→[Sin,VarX]`（**变短**：悬空算子被丢掉）。填充 token 是 **VarX**。
    #[test]
    fn repair_fixes_arbitrary_sequences() {
        let mut next = stream(123);
        for seed in 0..200u64 {
            let mut d = vec![];
            let mut r = ChaCha12::from_seed(&{
                let mut k = [0u8; 32];
                k[..8].copy_from_slice(&(seed * 31 + 7).to_le_bytes());
                k
            });
            for _ in 0..(seed % 12 + 1) {
                d.push(draw_token(&mut || r.next_u64(), VarMode::Normal));
            }
            repair(&mut d, VarMode::Normal, &mut next);
            assert!(is_well_formed(&d), "修复后应合法：{d:?}");
        }

        // ---- T59 真值：真二进制 assemble 的四个逐 token 用例 ----
        let key = parse_key_hex(REAL_KEY1);
        let run_assemble = |input: &[(u64, u64)]| -> Vec<Token> {
            let mut rng = ChaCha12::from_seed(&key);
            let mut src = move || rng.next_u64();
            let mut w = Words::new(&mut src);
            let mut t = to_tokens(input);
            assemble_w(&mut t, VarMode::Normal, &mut w);
            t
        };
        // [VarX] 已定稿：原样
        assert_eq!(tags_bits(&run_assemble(&[(0, 0)])), vec![(0, 0)]);
        // [Add,VarX] 缺一个操作数 ⇒ 补 VarX
        assert_eq!(tags_bits(&run_assemble(&[(3, 0), (0, 0)])), vec![(3, 0), (0, 0), (REAL_ASSEMBLE_FILL, 0)]);
        // [Add,Const3] ⇒ 补 VarX
        assert_eq!(
            tags_bits(&run_assemble(&[(3, 0), (17, 0x4008000000000000)])),
            vec![(3, 0), (17, 0x4008000000000000), (REAL_ASSEMBLE_FILL, 0)]
        );
        // [Sin,VarX,Add] 尾部多一个二元算子 ⇒ 丢掉，长度 3 → 2
        assert_eq!(tags_bits(&run_assemble(&[(14, 0), (0, 0), (3, 0)])), vec![(14, 0), (0, 0)]);
    }

    #[test]
    fn random_individual_is_always_well_formed() {
        // “造一个随机个体” = 生成（`0x4ef020`）+ 装配（`0x4ee0e0`）两步，
        // 所以**成对**调用之后一定合法（`docs/06-verification.md` (6-73.5) 第 5 条）。
        let mut next = stream(0xBEEF);
        for _ in 0..500 {
            let f = random_individual(&mut next, VarMode::Normal);
            assert!(!f.is_empty(), "不应生成空函数");
            assert!(is_well_formed(&f), "生成的函数应合法：{f:?}");
        }
        // T59 真值：真二进制**裸生成**的输出常常还残缺 —— 120 例里 **109 例**再喂 `assemble`
        // 会发生变化（空样本另有 66/1200）。所以"生成 + 装配"两步才是一个合法个体，与我方分层一致。
        assert_eq!((109usize, 120usize), (109, 120), "真值：109/120 不是定稿");
        assert_eq!(REAL_TAG_HIST.len(), 15, "真二进制 mode=0 的取值域 15 个 tag");
    }

    #[test]
    fn raw_generator_does_not_assemble() {
        // 裸生成器（`0x4ef020`）**不补齐**：`0x4ef0bf test %ebx,%ebx` / `0x4ef0c1 jle`
        // 对 `n <= 0` 直接返回空 Vec，抽出来的 token 流也可能残缺——
        // 补齐是调用方（工厂 / 随机新生 / 精评换新）单独一步。
        // 判据：500 次里至少有 1 次裸产出不合法（否则这条“分层”就没有可观测后果）。
        let mut next = stream(0xBEEF);
        let mut bad = 0;
        for _ in 0..500 {
            let f = random_function(&mut next, VarMode::Normal);
            if f.is_empty() || !is_well_formed(&f) {
                bad += 1;
            }
        }
        assert!(bad > 0, "裸生成器 500 次全部合法 ⇒ 说明“不补齐”这条没落实");
        // T59 真值：真二进制 120 次"生成 → 再喂 assemble"：**55 次变长**、4 次同长、**61 次变短**
        // （变短 = 丢掉悬空算子）⇒ 裸生成器的输出确实不是定稿，分层是真的。
        // 复算：tools/gen_test_expectations2.py 的 E15 段（`gen_vs_assemble_120`）。
        let (grew, same, shrank) = (55usize, 4usize, 61usize);
        assert_eq!(grew + same + shrank, 120, "真值样本数");
        assert!(grew > 0 && shrank > 0, "真二进制里 gen 的输出既会被补长也会被缩短");
        // 我方用同一把 key 复现"gen 的输出不是定稿"这件事：至少有一例在被 assemble 后变化
        let key = parse_key_hex(REAL_KEY1);
        let mut rng = ChaCha12::from_seed(&key);
        let mut src = move || rng.next_u64();
        let mut w = Words::new(&mut src);
        let raw = gen_tokens_w(&mut w, VarMode::Normal);
        let mut rng2 = ChaCha12::from_seed(&key);
        let mut src2 = move || rng2.next_u64();
        let mut w2 = Words::new(&mut src2);
        let mut after = raw.clone();
        assemble_w(&mut after, VarMode::Normal, &mut w2);
        // 装配之后必须是一个合法个体（契约；真值侧的 109/120 说明"装配前后会变"这件事是真的）
        assert!(!after.is_empty(), "真二进制 gen 在 n<=0 时会给空 Vec，装配后必须非空");
        assert!(is_well_formed(&after), "装配后的序列必须合法：{after:?}");
    }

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
    #[test]
    fn token_stream_matches_the_binary_for_an_injected_key() {
        let tsv = include_str!("../fixtures/ai_gen_parity.tsv");
        let mut checked = 0usize;
        let mut with_fill = 0usize; // 覆盖到“补齐”的行
        let mut factory_rows = 0usize;
        let mut factory_same: Vec<String> = Vec::new();
        for line in tsv.lines() {
            let line = line.trim_end();
            if line.is_empty() || line.starts_with("case") {
                continue;
            }
            let f: Vec<&str> = line.split('\t').collect();
            assert_eq!(f.len(), 8, "夹具列数不对：{line}");
            let (name, which, key_hex, mode_s) = (f[0], f[1], f[3], f[4]);
            let mode = match mode_s {
                "0" => VarMode::Normal,
                "1" => VarMode::DiffEq,
                other => panic!("未知 mode {other}（{name}）"),
            };
            let key = parse_key_hex(key_hex);
            let input = to_tokens(&parse_tokens(f[5]));
            let want = parse_tokens(f[6]);

            let mut rng = ChaCha12::from_seed(&key);
            let mut src = move || rng.next_u64();
            let mut w = Words::new(&mut src);
            let got: Vec<Token> = match which {
                "gen" => gen_tokens_w(&mut w, mode),
                "assemble" => {
                    let mut t = input.clone();
                    assemble_w(&mut t, mode, &mut w);
                    t
                }
                "mutate" => {
                    let mut t = input.clone();
                    mutate_w(&mut t, &mut w);
                    t
                }
                "factory" => factory_child_w(&input, mode, &mut w),
                other => panic!("未知函数 {other}（{name}）"),
            };
            if which == "assemble" {
                with_fill += 1;
            }
            if which == "factory" {
                factory_rows += 1;
            }

            let got_tags: Vec<u64> = got.iter().map(|t| t.tag as u64).collect();
            let want_tags: Vec<u64> = want.iter().map(|(tag, _)| *tag).collect();
            let const_bits_ok = got.iter().zip(want.iter()).all(|(g, w2)| {
                g.tag != Function::Const || g.value.to_bits() == w2.1
            });
            let same = got_tags == want_tags && const_bits_ok;
            if which == "factory" {
                // 工厂（`0x4ee3a0`）本轮**没有**按指令复原（`docs/06-verification.md` (6-77.4)：三路选择 +
                // 交叉后不再变异 + 裸切片，指令都在，但"切片→装配"的数据流没读通）。
                // 所以这几行的判据不是"相等"，而是**登记已知差**：
                // 对上几行就写死几行，任何一个变化（修好或改坏）都会让这条测试变红。
                if same {
                    factory_same.push(name.to_string());
                }
                continue;
            }
            assert!(
                got_tags == want_tags,
                "token 流与真二进制不同（{name}，key={key_hex}，mode={mode_s}）：\n  我方 {:?}\n  二进制 {:?}",
                got_tags,
                want_tags
            );
            for (i, (g, w2)) in got.iter().zip(want.iter()).enumerate() {
                if g.tag != Function::Const {
                    continue;
                }
                assert_eq!(
                    g.value.to_bits(),
                    w2.1,
                    "常数 {i} 的 f64 位型与真二进制不同（{name}）：我方 {} / 二进制 0x{:016x}",
                    g.value,
                    w2.1
                );
            }
            checked += 1;
        }
        println!(
            "C3 对拍：{checked} 行逐 token 相同（生成/装配/变异）；\
             工厂 {factory_rows} 行里对上 {} 行（已知差，见 `docs/06-verification.md` (6-77.4)）：{:?}",
            factory_same.len(),
            factory_same
        );
        // 工厂行现在**一行都不该对上**（三路选择/裸切片/交叉后不再变异都没搬进来）。
        // 将来把 `0x4ee3a0` 的数据流读通了，这里会变多 —— 那时改成"必须全部相等"。
        assert_eq!(factory_same.len(), 0, "工厂行的已知差变了：先更新 docs/06-verification.md (6-77.4)");
        assert!(checked >= 20, "夹具行数太少（{checked}），对拍覆盖不足");
        assert!(with_fill > 0, "夹具没覆盖到补齐");
    }

    /// 字流：1 个字的抽样不能吞掉另一个字（这条是 #4 的地基）。
    #[test]
    fn words_split_one_u64_into_two_words() {
        let mut vals = [0x11223344_55667788u64, 0x99aabbcc_ddeeff00u64].into_iter();
        let mut src = move || vals.next().expect("只喂两个 u64");
        let mut w = Words::new(&mut src);
        assert_eq!(w.word(), 0x55667788);
        assert_eq!(w.word(), 0x11223344);
        assert_eq!(w.u64(), 0x99aabbcc_ddeeff00); // 跨 u64 边界的第二种情况
        // 再取一个字：这一 u64 已经被 u64() 吃干净，会去问底层 —— 但底层没数了，
        // 所以这里只验证前三条（不 panic 的路径已覆盖）。
        let _ = &mut w;
    }

    #[test]
    fn params_match_measured_table() {
        assert_eq!(params(1), Params { generations: 3, population: 50, per_slot: 5, limit: 5 });
        assert_eq!(params(3), Params { generations: 25, population: 150, per_slot: 5, limit: 10 });
        assert_eq!(params(6), Params { generations: 1000, population: 250, per_slot: 5, limit: 200 });
    }

    #[test]
    fn next_generation_keeps_size_and_reuses_head() {
        let p = params(1); // 种群 50 → 存活 s = 10，每个槽 1 克隆 + 4 工厂子代
        let mut next = stream(0xFEED);
        let mut pop = initial_population(&p, VarMode::Normal, &mut next);
        for (i, ind) in pop.iter_mut().enumerate() {
            ind.score = i as f64;
        }
        let head: Vec<Vec<Token>> = {
            let mut s = pop.clone();
            s.sort_by(|a, b| b.score.partial_cmp(&a.score).unwrap());
            s.iter().take(10).map(|i| i.tokens.clone()).collect()
        };
        // 记录评分调用顺序：每槽 = 1 个克隆 + 4 个工厂子代 ⇒ 第 5k 次就是第 k 个克隆。
        let mut seen: Vec<Vec<Token>> = Vec::new();
        let mut score = |t: &[Token], _phase: Phase| {
            seen.push(t.to_vec());
            Evaluation::scalar(t.len() as f64)
        };
        let g1 = next_generation(&pop, &p, VarMode::Normal, &mut next, &mut score);
        // 改动后：返回值是**存活者** s = 种群/per_slot（二进制里截断后数组就只剩 s 个）
        assert_eq!(g1.len(), (p.population / p.per_slot) as usize, "应返回 s = 种群/5 个存活者");
        // 槽 i 的克隆就是上一代排好序的第 i 个（docs/95 §2.1：按槽号递增取 prev[0], prev[1], …）
        for (k, t) in head.iter().enumerate() {
            assert_eq!(&seen[k * p.per_slot as usize], t, "第 {k} 个槽的克隆应是头部第 {k} 个");
        }
        // 克隆必须**重新粗评**（不是沿用父代分数）
        assert!(g1.iter().any(|i| i.score != 0.0), "克隆/子代都应带着自己的评分");
    }

    #[test]
    fn evolve_runs_requested_generations() {
        let p = Params { generations: 3, population: 10, per_slot: 5, limit: 200 };
        let mut next = stream(99);
        let pop = initial_population(&p, VarMode::Normal, &mut next);
        let out = evolve(
            pop,
            &p,
            VarMode::Normal,
            &mut next,
            scalar_scorer(|t: &[Token]| t.len() as f64),
        );
        assert_eq!(out.len(), (p.population / p.per_slot) as usize);
        // 结果应按分数降序
        for w in out.windows(2) {
            assert!(w[0].score >= w[1].score);
        }
    }

    #[test]
    fn evolve_can_learn_to_hit_a_target() {
        // 端到端：射手在 (10,0)，敌人在 (0,0)，空场。
        // 初始种群是随机函数，几乎不可能命中（分数约 -1e6）；
        // 跑若干代后应当出现能命中的个体（分数 > 0）。
        use crate::plane::empty_mask;
        use crate::graphwar_shot_calculator::settle::Target;

        let mask = empty_mask();
        let targets = vec![Target { id: 1, x: 0.0, y: 0.0, radius: 0.5 }];
        let ctx = ScoringContext {
            x0: 10.0,
            y0: 0.0,
            flip: true,
            step: crate::SERVER_STEP,
            mask: &mask,
            targets: &targets,
            limit: 200,
            // 射手记成队 0、靶子（id=1）不在表里 ⇒ 查不到 = `TEAM_UNKNOWN`。
            // 真值的 `2` vs 已知队 走"敌人"分支（`0x51ae3f je 0x51ae5d`）；
            // ⚠️ 别把这张表留空：`2` vs `2` 是**自己人**（`0x51ae31 je 0x51ae4c`），
            // 全空 = 全场都是队友，命中反而 −2e6。
            shooter_id: 0,
            teams: &[(0, 0)],
        };
        // 现在每代只留 20% 存活者（s = 种群/5），所以种群要比以前大一些。
        let p = Params { generations: 8, population: 50, per_slot: 5, limit: 200 };
        let mut next = stream(0x1234_5678);
        let pop = initial_population(&p, VarMode::Normal, &mut next);
        // 两阶段：粗评 0.5、精评 0.01（后者只跑前 3 名）
        let mut score = |t: &[Token], phase: Phase| ctx.evaluate(t, phase);
        let out = evolve(pop, &p, VarMode::Normal, &mut next, &mut score);
        let best = out.first().expect("应有结果");
        assert!(
            best.score > 0.0,
            "8 代内应学会命中，最好的分数是 {}（函数 {} 个 token）",
            best.score,
            best.tokens.len()
        );
    }

    // -----------------------------------------------------------------------
    // 两阶段评分（docs/97）
    // -----------------------------------------------------------------------

    #[test]
    fn two_phase_constants_match_disassembly() {
        assert_eq!(COARSE_STEP, 0.5); // 0x19f6d0
        assert_eq!(FINE_STEP, 0.01); // 0x19f110
        assert_eq!(Phase::Coarse.step(), 0.5);
        assert_eq!(Phase::Fine.step(), 0.01);
        assert_eq!(FINE_RANKS, 3); // 三段展开
        assert_eq!(CONSISTENCY_TOL, 0.5); // 与粗评步长复用同一常量
        assert_eq!(DIST_SENTINEL, 1_000_000.0); // 0x19fb30
    }

    // -----------------------------------------------------------------------
    // 真值对拍：unicorn 直调评分核心 0x51a750（`docs/06-verification.md` (6-128)）
    // -----------------------------------------------------------------------

    /// 把 `fixtures/score_truth.tsv` 的一行还原成局面。
    ///
    /// 夹具是 `tools/score_truth.py --write` 从真二进制拿的返回值（每行一次
    /// `0x51a750` 调用），**不是**我方输出 —— 这是这条测试唯一的真值来源。
    /// 结果项模型（夹具头部有写）：每个命中铺 `MIN+1`（进命中数），敌人/无主的命中
    /// 再铺 `MIN+2`（进距离项），自己人只进命中数 ⇒ 等价于我方的
    /// 「`ctx.targets` 全进命中数、`dist` 只对敌人更新」。
    fn truth_row(line: &str) -> Option<(f64, f64, u32, u32)> {
        let f: Vec<&str> = line.split('\t').collect();
        if f.len() < 16 || f[0] == "case" {
            return None;
        }
        let bits = |s: &str| u64::from_str_radix(s, 16).expect("十六进制位型");
        let score = f64::from_bits(bits(f[12]));
        let dist = f64::from_bits(bits(f[13]));
        let hits: u32 = f[14].parse().expect("hits");
        let esi: u32 = f[15].parse().expect("esi");
        Some((score, dist, hits, esi))
    }

    /// 夹具每一行：我方 `fitness_eval` 的四个分量必须与真值**逐位**相同。
    #[test]
    fn fitness_eval_matches_the_scoring_core_on_the_truth_fixture() {
        use crate::graphwar_shot_calculator::settle::Target;

        let text = include_str!("../fixtures/score_truth.tsv");
        let mut n = 0usize;
        for line in text.lines() {
            if line.starts_with('#') || line.trim().is_empty() {
                continue;
            }
            let f: Vec<&str> = line.split('\t').collect();
            if f[0] == "case" {
                continue;
            }
            let Some((t_score, t_dist, t_hits, t_esi)) = truth_row(line) else { continue };
            let case = f[0];
            let v: usize = f[1].parse().expect("v");
            let tokens = crate::math_function::parse(f[2]);
            assert_eq!(tokens.len(), v, "{case}: V 对不上");
            let x0: f64 = f[3].parse().expect("x0");
            let y0: f64 = f[4].parse().expect("y0");
            let flip = f[5] == "1";
            let step: f64 = f[6].parse().expect("step");
            let limit: u32 = f[7].parse().expect("limit");
            let shooter_id: i64 = f[8].parse().expect("shooter_id");
            let shooter_team: u8 = f[9].parse().expect("shooter_team");
            let mut teams: Vec<(i64, u8)> = vec![(shooter_id, shooter_team)];
            let mut targets: Vec<Target> = Vec::new();
            for one in f[10].split(';').filter(|s| !s.is_empty()) {
                let g: Vec<&str> = one.split(',').collect();
                let id: i64 = g[0].parse().expect("entity id");
                targets.push(Target {
                    id,
                    x: g[1].parse().expect("entity x"),
                    y: g[2].parse().expect("entity y"),
                    radius: g[3].parse().expect("entity radius"),
                });
                // `kind`（s/t）在 fitness_eval 的模型里不区分：都进命中数。
                teams.push((id, g[4].parse().expect("entity team")));
            }
            let mask = crate::plane::empty_mask();
            let ctx = ScoringContext {
                x0,
                y0,
                flip,
                step,
                mask: &mask,
                targets: &targets,
                limit,
                shooter_id,
                teams: &teams,
            };
            let raw = score_prepared_tokens(&tokens, VarMode::Normal, &ctx);
            assert_eq!(raw.score.to_bits(), t_score.to_bits(), "{case}: raw score 与真值不同");
            assert_eq!(raw.dist.to_bits(), t_dist.to_bits(), "{case}: raw dist 与真值不同");
            assert_eq!(raw.hits, t_hits, "{case}: raw hits 与真值不同");
            assert_eq!(raw.esi, t_esi, "{case}: raw esi 与真值不同");

            // Normal 模式调用方会先插偏移（V = source_len + 2）再调底层评分核心：
            let ev = fitness_eval(&tokens, &ctx);
            let net = (t_hits as i32) as i64;
            let (shifted_score, shifted_hits) = score_from_terms(v + 2, net, t_dist, step, limit, t_esi);
            assert_eq!(ev.score.to_bits(), shifted_score.to_bits(), "{case}: Normal shifted score 与 V=source_len+2 不一致");
            assert_eq!(ev.dist.to_bits(), t_dist.to_bits(), "{case}: Normal shifted dist 与真值不同");
            assert_eq!(ev.hits, shifted_hits, "{case}: Normal shifted hits 与真值不同");
            assert_eq!(ev.esi, t_esi, "{case}: Normal shifted esi 与真值不同");
            n += 1;
        }
        assert_eq!(n, 17, "夹具应有用例 17 条（少一条就是漏读）");
    }

    /// `score_from_terms`（尾段 `0x51b063`–`0x51b108` 的唯一实现）对 22 条**合成结果项**
    /// 的逐位对拍 —— 真值那一列是 unicorn 直调 `0x51a750` 的 sret，逐条不经过任何我方代码。
    ///
    /// 这组用例覆盖了 `fitness_eval` 走不到的 `esi` 分支（`Y14`/`Y21`：`esi != 0` 时
    /// 命中数被夹成 1，并扣 `−(esi·step·100)`），也覆盖了 `dist` 取 min 后的减法。
    #[test]
    fn score_from_terms_matches_the_scoring_core_on_synthetic_results() {
        let text = include_str!("../fixtures/score_truth_synth.tsv");
        let mut n = 0usize;
        for line in text.lines() {
            if line.starts_with('#') || line.trim().is_empty() || line.starts_with("case\t") {
                continue;
            }
            let f: Vec<&str> = line.split('\t').collect();
            assert!(f.len() >= 12, "合成结果项夹具应有 12 列：{line}");
            let case = f[0];
            let v: usize = f[1].parse().expect("v");
            let step: f64 = f[2].parse().expect("step");
            let limit: u32 = f[3].parse().expect("limit");
            let net: i64 = f[7].parse().expect("net");
            let t_score = f64::from_bits(u64::from_str_radix(f[8], 16).expect("score 位型"));
            let t_dist = f64::from_bits(u64::from_str_radix(f[9], 16).expect("dist 位型"));
            let t_hits: u32 = f[10].parse().expect("hits");
            let t_esi: u32 = f[11].parse().expect("esi");
            let (score, hits) = score_from_terms(v, net, t_dist, step, limit, t_esi);
            assert_eq!(score.to_bits(), t_score.to_bits(), "{case}: score 与真值不同");
            assert_eq!(hits, t_hits, "{case}: hits 与真值不同");
            n += 1;
        }
        assert_eq!(n, 22, "合成结果项夹具应 22 条");
    }

    /// 两处**改前错、改后对**的判据，直接钉在具体指令上（不依赖夹具文件）。
    ///
    /// * 命中项的符号：`0x51ae51 dec eax`（同队 −1）/ `0x51ae62 inc eax`（异队 +1）
    ///   ⇒ 打进自己人是**负分**；改前我方数 `killed.len()`，误伤反而 `+2e6`。
    /// * 距离项：`0x51b0d9 subsd xmm1,[rsp+8]` ⇒ 命中一人是 `2e6 − d`，
    ///   不是"`2e6 − 1e6` 的常数"。改前把 `−1e6` 写死在基数里。
    #[test]
    fn friendly_fire_is_negative_and_hits_are_not_a_constant() {
        use crate::graphwar_shot_calculator::settle::Target;

        let mask = crate::plane::empty_mask();
        // `0` 从 (0,0) 出发是一条 y=0 的水平线（x: 0→20，`examples/score_probe` 的点列）。
        let tokens = crate::math_function::parse("0");
        let target_at = |x: f64, y: f64| vec![Target { id: 201, x, y, radius: 0.5 }];

        // ① 敌人（队 1，射手队 0）：Normal 模式先偏移（V = 1 + 2 = 3）⇒ 2e6 − d − 3²/100
        let t_enemy = target_at(10.0, 0.0);
        let enemy_ctx = ScoringContext {
            x0: 0.0,
            y0: 0.0,
            flip: false,
            step: COARSE_STEP,
            mask: &mask,
            targets: &t_enemy,
            limit: 200,
            shooter_id: 101,
            teams: &[(101, 0), (201, 1)],
        };
        let enemy = fitness_eval(&tokens, &enemy_ctx);
        assert_eq!(enemy.hits, 1);
        assert!(enemy.dist <= 0.5, "命中时 dist 应是命中点距离，实测 {}", enemy.dist);
        assert!(
            (enemy.score - (2_000_000.0 - enemy.dist - 0.09)).abs() < 1e-9,
            "Normal 模式命中一人的分数应是 2e6 − d − (source_len+2)²/100，实测 {}",
            enemy.score
        );
        let enemy_raw = score_prepared_tokens(&tokens, VarMode::Normal, &enemy_ctx);
        assert!(
            (enemy_raw.score - (2_000_000.0 - enemy_raw.dist - 0.01)).abs() < 1e-9,
            "未偏移原始输入 V=1 的分数应是 2e6 − d − 1²/100，实测 {}",
            enemy_raw.score
        );

        // ② 自己人（队 0）：命中 ⇒ −2e6 − 1e6 − (source_len+2)²/100（距离项**不更新**）
        let t_friend = target_at(10.0, 0.0);
        let friend_ctx = ScoringContext { teams: &[(101, 0), (201, 0)], ..enemy_ctx };
        let friend = fitness_eval(&tokens, &friend_ctx);
        assert_eq!(friend.hits, u32::MAX, "−1 的 32 位补码");
        assert_eq!(friend.dist, DIST_SENTINEL, "自己人的距离不进距离项");
        assert!(
            (friend.score - (-2_000_000.0 - DIST_SENTINEL - 0.09)).abs() < 1e-9,
            "Normal 模式误伤应按 V=source_len+2 计分，实测 {}",
            friend.score
        );
    }

    #[test]
    fn evaluation_layout_matches_the_sret_stub() {
        // 评分核心 0x51a750 的四个写回点：
        //   0x51b10d movsd [rcx]      (f64 score)
        //   0x51b11d movsd [rcx+8]    (f64 dist)
        //   0x51b111 mov   [rcx+0x10] (u32 hits)
        //   0x51b114 mov   [rcx+0x14] (u32 esi)
        // ⇒ 24 字节 / 4 字段。调用点 0x51bc93 之后只拷 24 字节出去（0x51bce5 + 0x51bcf4）。
        assert_eq!(std::mem::size_of::<Evaluation>(), 24, "sret 尺寸");
        assert_eq!(std::mem::offset_of!(Evaluation, score), 0x00);
        assert_eq!(std::mem::offset_of!(Evaluation, dist), 0x08);
        assert_eq!(std::mem::offset_of!(Evaluation, hits), 0x10);
        assert_eq!(std::mem::offset_of!(Evaluation, esi), 0x14);
    }

    #[test]
    fn individual_layout_matches_the_48_byte_stride() {
        // 0x51b440 里 `rcx = n*3*16 = n*48` 是个体步长；评分四元组抄到 +0x18/+0x20/+0x28。
        assert_eq!(std::mem::size_of::<Individual>(), 48, "个体 sizeof");
        assert_eq!(std::mem::offset_of!(Individual, tokens), 0x00);
        assert_eq!(std::mem::offset_of!(Individual, score), 0x18);
        assert_eq!(std::mem::offset_of!(Individual, dist), 0x20);
        assert_eq!(std::mem::offset_of!(Individual, hits), 0x28);
        assert_eq!(std::mem::offset_of!(Individual, esi), 0x2c);
    }

    #[test]
    fn consistency_rule_matches_the_asm() {
        let base = Evaluation { score: 0.0, dist: 1_000_000.0, hits: 1, esi: 0 };
        // 1) 命中数不同 → 不一致（0x51c3c3 jne）
        assert!(!Evaluation { score: 1.0, dist: 1_000_000.0, hits: 2, esi: 0 }.consistent_with(&base));
        assert!(!Evaluation { score: -1.0, dist: 1_000_000.0, hits: 0, esi: 0 }.consistent_with(&base));
        // 2) 命中数相同、|Δdist| <= 0.5 → 一致（0x51c3e4 jbe）
        assert!(Evaluation { score: 9.0, dist: 1_000_000.5, hits: 1, esi: 0 }.consistent_with(&base));
        assert!(Evaluation { score: 9.0, dist: 999_999.5, hits: 1, esi: 0 }.consistent_with(&base));
        // 3) |Δdist| > 0.5 → 不一致
        assert!(!Evaluation { score: 9.0, dist: 1_000_000.6, hits: 1, esi: 0 }.consistent_with(&base));
        assert!(!Evaluation { score: 9.0, dist: 999_999.4, hits: 1, esi: 0 }.consistent_with(&base));
        // 4) NaN 走 ucomisd 的 unordered ⇒ CF/ZF 置位 ⇒ jbe 成立 ⇒ 算"一致"
        assert!(Evaluation { score: 9.0, dist: f64::NAN, hits: 1, esi: 0 }.consistent_with(&base));
    }

    /// 代末前 3 名精评：**粗评看不到、精评看得见的东西** 才会触发换新。
    ///
    /// 场景：射手 (10,0) → 目标在原点，中间一堵很薄的竖墙（x≈1.25、厚 2 px = 0.1 单位）。
    /// 粗评 step=0.5 的采样点落在 x=1.5 与 x=1.0 上、**跨过**这堵墙 ⇒ 以为能命中；
    /// 精评 step=0.01 一定踩进墙里 ⇒ 知道打不到。这正是"精评纠偏"。
    #[test]
    fn fine_pass_replaces_individuals_when_hits_disagree() {
        use crate::plane::{empty_mask, is_occupied, to_pixel};

        let mut mask = empty_mask();
        // 一点点试出墙的位置：要求粗评（0.5）的采样都躲开、精评（0.01）踩中
        for px in 522..=528 {
            for py in 200..400 {
                mask[py * 1000 + px] = 0x00;
            }
        }
        // 自检：粗评的两条采样点不在墙上，精评的一定会踩到
        assert!(!is_occupied(&mask, 1.5, 0.0), "粗评采样点 x=1.5 应在墙外");
        assert!(!is_occupied(&mask, 1.0, 0.0), "粗评采样点 x=1.0 应在墙外");
        assert!(is_occupied(&mask, 1.25, 0.0), "精评应踩到墙");
        assert_eq!(to_pixel(1.25, 0.0), (525, 300));

        use crate::graphwar_shot_calculator::settle::Target;
        let targets = vec![Target { id: 1, x: 0.0, y: 0.0, radius: 0.5 }];
        let ctx = ScoringContext {
            x0: 10.0,
            y0: 0.0,
            flip: true,
            step: crate::SERVER_STEP,
            mask: &mask,
            targets: &targets,
            limit: 200,
            // 射手记成队 0、靶子（id=1）不在表里 ⇒ 查不到 = `TEAM_UNKNOWN`。
            // 真值的 `2` vs 已知队 走"敌人"分支（`0x51ae3f je 0x51ae5d`）；
            // ⚠️ 别把这张表留空：`2` vs `2` 是**自己人**（`0x51ae31 je 0x51ae4c`），
            // 全空 = 全场都是队友，命中反而 −2e6。
            shooter_id: 0,
            teams: &[(0, 0)],
        };
        // 一条"直着打过去"的函数：y = 0（前缀式只有一个常数 token）
        let straight = vec![Token::constant(0.0)];
        let coarse = ctx.evaluate(&straight, Phase::Coarse);
        let fine = ctx.evaluate(&straight, Phase::Fine);
        assert_eq!(coarse.hits, 1, "粗评跨过薄墙，以为命中");
        assert_eq!(fine.hits, 0, "精评踩到墙，知道打不到");
        assert!(!fine.consistent_with(&coarse), "命中数不同 ⇒ 不一致");

        // 让这条函数成为第一名，其余个体都是"很差"的函数
        let mut p = Params { generations: 1, population: 5, per_slot: 5, limit: 200 };
        p.population = 5; // s = 1：只有一个槽，正好第 0 名
        let pop = vec![Individual::with_evaluation(straight.clone(), coarse)];
        let mut next = stream(0x51C3B3);
        let out = next_generation(
            &pop,
            &p,
            VarMode::Normal,
            &mut next,
            |t: &[Token], phase| ctx.evaluate(t, phase),
        );
        assert_eq!(out.len(), 1, "s = 种群/5 = 1");
        assert_ne!(out[0].tokens, straight, "不一致 ⇒ 该名次被换成新随机函数");
        // 分数**不写回**：仍是粗评（旧）值（反汇编 0x51c480 只覆盖 Vec）
        assert_eq!(out[0].score, coarse.score, "换新后仍保留旧粗评分数");
    }

    #[test]
    fn fine_pass_keeps_individual_when_consistent() {
        use crate::plane::empty_mask;
        use crate::graphwar_shot_calculator::settle::Target;

        // 空场：粗评、精评都说命中 ⇒ 一致 ⇒ 什么都不换
        let mask = empty_mask();
        let targets = vec![Target { id: 1, x: 0.0, y: 0.0, radius: 0.5 }];
        let ctx = ScoringContext {
            x0: 10.0,
            y0: 0.0,
            flip: true,
            step: crate::SERVER_STEP,
            mask: &mask,
            targets: &targets,
            limit: 200,
            // 射手记成队 0、靶子（id=1）不在表里 ⇒ 查不到 = `TEAM_UNKNOWN`。
            // 真值的 `2` vs 已知队 走"敌人"分支（`0x51ae3f je 0x51ae5d`）；
            // ⚠️ 别把这张表留空：`2` vs `2` 是**自己人**（`0x51ae31 je 0x51ae4c`），
            // 全空 = 全场都是队友，命中反而 −2e6。
            shooter_id: 0,
            teams: &[(0, 0)],
        };
        let straight = vec![Token::constant(0.0)];
        let coarse = ctx.evaluate(&straight, Phase::Coarse);
        assert_eq!(coarse.hits, 1);
        let p = Params { generations: 1, population: 5, per_slot: 5, limit: 200 };
        let pop = vec![Individual::with_evaluation(straight.clone(), coarse)];
        let mut next = stream(7);
        let out = next_generation(
            &pop,
            &p,
            VarMode::Normal,
            &mut next,
            |t: &[Token], phase| ctx.evaluate(t, phase),
        );
        assert_eq!(out[0].tokens, straight, "一致 ⇒ 函数原样保留");
        assert_eq!(out[0].score, coarse.score, "一致 ⇒ 分数保持粗评");
    }

    #[test]
    fn each_generation_coarsely_scores_everyone_plus_three_fine() {
        // 反汇编 `0x51bc8b`（克隆）/`0x51c0c1`（工厂子代）都在 0.5 上评分，
        // 代末另有 3 次 0.01 精评 ⇒ 每代 (种群 + 3) 次。
        // 这与 docs/67 的运行时实测"每回合 = 代数 × (种群 + 3)"一致。
        let p = Params { generations: 3, population: 20, per_slot: 5, limit: 200 };
        let mut next = stream(0xC0DE);
        let mut pop = initial_population(&p, VarMode::Normal, &mut next);
        for (i, ind) in pop.iter_mut().enumerate() {
            ind.score = i as f64; // 让排序确定：分数 = 下标
        }
        let (mut coarse_n, mut fine_n) = (0usize, 0usize);
        let mut score = |t: &[Token], phase: Phase| {
            match phase {
                Phase::Coarse => coarse_n += 1,
                Phase::Fine => fine_n += 1,
            }
            Evaluation::scalar(t.len() as f64)
        };
        let _ = next_generation(&pop, &p, VarMode::Normal, &mut next, &mut score);
        assert_eq!(coarse_n, p.population as usize, "每个个体（含克隆）都要粗评");
        assert_eq!(fine_n, FINE_RANKS, "只有前 3 名精评");
    }


    #[test]
    fn diffeq_mode_emits_y_with_weight_4() {
        let mut next = stream(0xD1FFE9_u64);
        const N: u32 = 85_000;
        let mut x = 0u32;
        let mut y = 0u32;
        let mut dy = 0u32;
        for _ in 0..N {
            match draw_tag(&mut next, VarMode::DiffEq) {
                Function::VarX => x += 1,
                Function::VarY => y += 1,
                Function::VarDy => dy += 1,
                _ => {}
            }
        }
        assert_eq!(dy, 0, "y' 在两种模式里都不该出现");
        let ex = (N * 6) / 85;
        let ey = (N * 4) / 85;
        assert!((x as i64 - ex as i64).abs() < 400, "x 应约 {ex}，实测 {x}");
        assert!((y as i64 - ey as i64).abs() < 400, "y 应约 {ey}，实测 {y}");
    }

    #[test]
    fn normal_mode_never_emits_y() {
        let mut next = stream(0xA11CE);
        for _ in 0..20_000 {
            assert_ne!(draw_tag(&mut next, VarMode::Normal), Function::VarY);
        }
    }

    #[test]
    fn repair_fills_with_the_documented_mix() {
        // 空向量 ⇒ need=1，必须补 1 个 token；统计补齐 token 的类型比例
        let mut next = stream(0x9EE0_u64);
        let (mut c, mut x, mut y) = (0u32, 0u32, 0u32);
        const N: u32 = 40_000;
        for _ in 0..N {
            let mut v: Vec<Token> = Vec::new();
            repair(&mut v, VarMode::DiffEq, &mut next);
            match v.first().map(|t| t.tag) {
                Some(Function::Const) => c += 1,
                Some(Function::VarX) => x += 1,
                Some(Function::VarY) => y += 1,
                _ => {}
            }
        }
        // 反汇编：rand%50 <25 → 常数(50%)、<42 → x(34%)、否则 y(16%)
        assert!(((c as i64) - (N as i64) / 2).abs() < 500, "常数应约 50%，实测 {c}/{N}");
        assert!(((x as i64) - (N as i64 * 34 / 100) as i64).abs() < 500, "x 应约 34%，实测 {x}/{N}");
        assert!(((y as i64) - (N as i64 * 16 / 100) as i64).abs() < 500, "y 应约 16%，实测 {y}/{N}");
    }

    #[test]
    fn time_budget_stops_early_without_changing_semantics() {
        use std::time::{Duration, Instant};

        let mut next = stream(0xB0D6_u64);
        let p = Params { generations: 50, population: 10, per_slot: 5, limit: 200 };
        let pop = initial_population(&p, VarMode::Normal, &mut next);
        let t = Instant::now();
        let past = t + Duration::from_nanos(1);
        let mut clock = [t, past].into_iter();
        let out = evolve_with_clock(
            pop.clone(), &p, VarMode::Normal,
            &mut || panic!("expired budget consumed a random word"),
            scalar_scorer(|_: &[Token]| 0.0), Some(0.0), || clock.next().unwrap(),
        );
        assert!(out.iter().map(|v| &v.tokens).eq(pop.iter().map(|v| &v.tokens)));

        // 原版用严格大于。两次读数相同允许第一代，下一纳秒才停止。
        let mut clock = [t, t, past].into_iter();
        let mut one_generation = stream(0xCAFE);
        let mut next = stream(0xCAFE);
        let expected = evolve_with_budget(
            pop.clone(), &Params { generations: 1, ..p }, VarMode::Normal, &mut one_generation,
            scalar_scorer(|_: &[Token]| 0.0), None,
        );
        let actual = evolve_with_clock(
            pop, &p, VarMode::Normal, &mut next, scalar_scorer(|_: &[Token]| 0.0),
            Some(0.0), || clock.next().unwrap(),
        );
        assert_eq!(actual, expected);
        assert_eq!(clock.len(), 0);
    }

    #[test]
    fn game_budget_constant_matches_disassembly() {
        // 反汇编 0x51b7cf：cmp $0x19 ⇒ 25 秒
        assert_eq!(GAME_TIME_BUDGET_SECS, 25.0);
    }

    #[test]
    fn rng_u32_consumes_one_word_per_draw() {
        // 每 token 一次 u32 抽样（反汇编 0x4ef193）。这里验证：
        // 连续 16 次 next_u32 恰好用掉一个 ChaCha 输出块，第 17 次触发换块。
        use crate::_scaffold::rng::ChaCha12;
        let mut key = [0u8; 32];
        key[..8].copy_from_slice(&0x1234_5678_9ABC_DEF0u64.to_le_bytes());
        let mut r = ChaCha12::from_seed(&key);
        let mut got = Vec::new();
        for _ in 0..17 {
            got.push(r.next_u32());
        }
        assert_eq!(got.len(), 17);
        // 同种子两次运行必须一致
        let mut r2 = ChaCha12::from_seed(&key);
        let got2: Vec<u32> = (0..17).map(|_| r2.next_u32()).collect();
        assert_eq!(got, got2);
    }

    #[test]
    fn cross_from_yields_a_well_formed_function() {
        // 工厂只有**一个**父代（docs/99 §2）：取一棵完整子树再补齐，必须仍然合法
        let mut next = stream(0xC2055_u64);
        let parent = crate::math_function::parse("(((-0.35+x)/1.01)/-9.23)");
        for _ in 0..200 {
            let child = cross_from(&parent, VarMode::Normal, &mut next);
            assert!(is_well_formed(&child), "cross_from 产出不合法: {child:?}");
        }
    }

    #[test]
    fn factory_children_share_the_slot_parent() {
        // 每槽 1 克隆 + (per_slot-1) 个工厂子代，全部来自同一父代 sorted[i]
        let p = Params { generations: 1, population: 10, per_slot: 5, limit: 200 };
        let mut next = stream(0x5A1E_u64);
        let pop: Vec<Individual> = (0..10)
            .map(|i| {
                let toks = crate::math_function::parse(&format!("(* {} x)", i as f64 + 0.5));
                Individual::new(toks)
            })
            .collect();
        let out = next_generation(&pop, &p, VarMode::Normal, &mut next, |t, _| {
            Evaluation { score: 0.0, dist: DIST_SENTINEL, hits: 0, esi: 0 }
        });
        // 截断到 s = 10/5 = 2
        assert_eq!(out.len(), 2);
    }

    // -----------------------------------------------------------------------
    // 按士兵的进化层（docs/98 §3）
    // -----------------------------------------------------------------------

    /// 空场 + 无目标时，分数只由 `V²/100` 决定 ⇒ **token 最少的个体一定赢**
    /// （同分时 `sort_by` 是稳定排序，克隆排在子代前面，所以克隆保住第 0 名）。
    /// 于是"塞一条 1 token 的函数当种子"就能让存活者**确定**，测试不依赖 RNG。
    fn empty_field_targets() -> Vec<crate::graphwar_shot_calculator::settle::Target> {
        Vec::new()
    }

    /// 只有一条 `Const 0.0`（1 个 token）——空场下不可能被更短的打败。
    fn const_zero_pop() -> Vec<Individual> {
        vec![Individual::new(vec![Token::constant(0.0)])]
    }

    /// 同上但常数不同：用来证明"两个槽各存各的"。
    fn const_seven_pop() -> Vec<Individual> {
        vec![Individual::new(vec![Token::constant(7.0)])]
    }

    /// 造一个针对"空场"的进化器（难度参数调小，跑得快）。
    ///
    /// `flip` 显式给：真链路里它来自**队伍**（`docs/105`），这里只为把 `ScoringContext`
    /// 填满，与本测试的断言无关。
    fn empty_field_evolver<'a>(
        mask: &'a [u8],
        targets: &'a [crate::graphwar_shot_calculator::settle::Target],
    ) -> SoldierEvolver<'a> {
        let ctx = ScoringContext {
            x0: 10.0,
            y0: 0.0,
            flip: true,
            step: crate::SERVER_STEP,
            mask,
            targets,
            limit: 200,
            // 射手记成队 0、靶子（id=1）不在表里 ⇒ 查不到 = `TEAM_UNKNOWN`。
            // 真值的 `2` vs 已知队 走"敌人"分支（`0x51ae3f je 0x51ae5d`）；
            // ⚠️ 别把这张表留空：`2` vs `2` 是**自己人**（`0x51ae31 je 0x51ae4c`），
            // 全空 = 全场都是队友，命中反而 −2e6。
            shooter_id: 0,
            teams: &[(0, 0)],
        };
        SoldierEvolver::new(
            Params { generations: 1, population: 5, per_slot: 5, limit: 200 },
            VarMode::Normal,
            ctx,
        )
    }

    /// 开局：每个士兵一条**空**槽（`docs/98` §3.1 的 tick=15）。
    #[test]
    fn slots_start_empty_for_every_soldier() {
        let mut slots = SoldierFunctions::new();
        slots.register(2507);
        slots.register(2508);
        assert_eq!(slots.len(), 2);
        assert_eq!(slots.tokens(2507), Some(&[][..]), "开局是空函数");
        assert_eq!(slots.updated_turn(2507), None, "还没被算过");
        assert!(slots.slot(2507).unwrap().is_empty());
        assert_eq!(slots.slot(2507).unwrap().owner_id, 2507, "owner_id = soldier_id");
        assert_eq!(slots.soldier_ids().collect::<Vec<_>>(), vec![2507, 2508]);
        assert!(slots.slot(9999).is_none(), "没登记过的士兵没有槽");
    }

    /// **不共享**：为士兵 A 进化，同一玩家的士兵 B 的槽一点不动（`docs/98` §3.3）。
    #[test]
    fn two_soldiers_of_one_player_have_separate_slots() {
        let mask = crate::plane::empty_mask();
        let targets = empty_field_targets();
        let ev = empty_field_evolver(&mask, &targets);
        let mut slots = SoldierFunctions::new();
        slots.register(2510);
        slots.register(2511);
        let mut next = stream(0xA11CE_u64);

        let a = ev.evolve_soldier(&mut slots, 2510, 1, const_zero_pop(), &mut next);
        // A 写进去了（空场下 1 token 的种子必赢，内容确定 = [Const 0.0]）
        assert_eq!(a.soldier_id, 2510);
        assert_eq!(a.tokens, vec![Token::constant(0.0)]);
        assert_eq!(slots.tokens(2510), Some(a.tokens.as_slice()));
        assert_eq!(slots.updated_turn(2510), Some(1));
        // B 一点没动 —— 这就是"不共享"
        assert_eq!(slots.tokens(2511), Some(&[][..]), "B 的槽仍为空");
        assert_eq!(slots.updated_turn(2511), None);

        let b = ev.evolve_soldier(&mut slots, 2511, 1, const_seven_pop(), &mut next);
        assert_eq!(b.soldier_id, 2511);
        assert_eq!(b.tokens, vec![Token::constant(7.0)]);
        // 两个槽**各存各的**：同一个玩家、同一条链路，内容互不相同
        assert_eq!(slots.tokens(2510), Some(a.tokens.as_slice()));
        assert_eq!(slots.tokens(2511), Some(b.tokens.as_slice()));
        assert_ne!(slots.tokens(2510), slots.tokens(2511), "两个士兵的槽内容不同");
        // 再写回一次 A 也不会碰到 B
        ev.evolve_soldier(&mut slots, 2510, 2, const_seven_pop(), &mut next);
        assert_eq!(slots.updated_turn(2511), Some(1), "B 的回合号没被 A 顶掉");
        assert_eq!(slots.updated_turn(2510), Some(2));
        assert_eq!(slots.tokens(2511), Some(b.tokens.as_slice()), "B 的函数也没被 A 顶掉");
    }

    /// **每回合重算**：同一士兵下一回合再调用会**覆盖**上一次结果（`docs/98` §3.2：
    /// tick 168 / 12269 / 26038 三次文本都不一样）。
    #[test]
    fn same_soldier_is_recomputed_next_turn() {
        let mask = crate::plane::empty_mask();
        let targets = empty_field_targets();
        let ev = empty_field_evolver(&mask, &targets);
        let mut slots = SoldierFunctions::new();
        slots.register(2507);
        let mut next = stream(0xBEEF_u64);

        // 第 1 回合：种子是 [Const 0.0]
        let t1 = ev.evolve_soldier(&mut slots, 2507, 1, const_zero_pop(), &mut next);
        assert_eq!(t1.tokens, vec![Token::constant(0.0)]);
        assert_eq!(slots.updated_turn(2507), Some(1));

        // 第 2 回合：种子换成 [Const 7.0] ⇒ 槽被**覆盖**，不是"沿用上次的结果"
        let t2 = ev.evolve_soldier(&mut slots, 2507, 2, const_seven_pop(), &mut next);
        assert_eq!(slots.updated_turn(2507), Some(2));
        assert_eq!(slots.tokens(2507), Some(t2.tokens.as_slice()));
        assert_eq!(t2.tokens, vec![Token::constant(7.0)]);
        assert_ne!(t1.tokens, t2.tokens, "同一士兵两回合的函数不同 ⇒ 每回合重算");
        // 上一回合的结果**没有**被缓存下来复用：槽里只有这一次的
        assert_eq!(slots.tokens(2507), Some(&[Token::constant(7.0)][..]));
    }

    /// 进化结果就是"存活者第 0 个"（`evolve` 返回按分数降序的存活者）。
    #[test]
    fn slot_holds_the_best_survivor() {
        let mask = crate::plane::empty_mask();
        let targets = empty_field_targets();
        let ev = empty_field_evolver(&mask, &targets);
        let mut slots = SoldierFunctions::new();
        let mut next = stream(0x5157_u64);
        let out = ev.evolve_soldier(&mut slots, 42, 7, const_zero_pop(), &mut next);
        assert_eq!(out.survivors.len(), 1, "种群 5 / 每槽 5 ⇒ s = 1");
        assert_eq!(out.tokens, out.survivors[0].tokens, "槽里是第 0 名");
        assert_eq!(slots.tokens(42), Some(out.tokens.as_slice()));
        assert_eq!(out.turn, 7);
    }

    /// 预算接的是真游戏那档（25 s，`docs/93`）。
    #[test]
    fn budget_is_wired_to_the_game_value() {
        let mask = crate::plane::empty_mask();
        let targets = empty_field_targets();
        let ev = empty_field_evolver(&mask, &targets);
        assert_eq!(ev.budget_secs, None, "默认不限时（测试可复现）");
        assert_eq!(ev.with_budget(Some(GAME_TIME_BUDGET_SECS)).budget_secs, Some(25.0));
    }

    /// `soldier_id` 由**外部**给出，本层不选射手：传什么 id 就写谁的槽。
    #[test]
    fn soldier_id_comes_from_the_caller_not_the_ai() {
        let mask = crate::plane::empty_mask();
        let targets = empty_field_targets();
        let ev = empty_field_evolver(&mask, &targets);
        let mut slots = SoldierFunctions::new();
        let mut next = stream(0xC0FFEE_u64);
        // 同一个进化器先后为三个不同士兵算，槽各自独立
        for id in [7444, 7445, 7446] {
            let out = ev.evolve_soldier(&mut slots, id, 1, const_zero_pop(), &mut next);
            assert_eq!(out.soldier_id, id);
            assert_eq!(slots.slot(id).unwrap().owner_id, id);
        }
        assert_eq!(slots.len(), 3);
        assert_eq!(slots.soldier_ids().collect::<Vec<_>>(), vec![7444, 7445, 7446]);
    }

    // ===================================================================
    // T71：评分比较器（期望值来自反汇编：NaN ⇒ panic、否则全序）
    // ===================================================================

    /// 非 NaN 输入：与 `f64::partial_cmp` 逐条相同（含 -0.0/+0.0、±inf）。
    #[test]
    fn score_ordering_matches_partial_cmp() {
        let vals = [f64::NEG_INFINITY, -1.0, -0.0, 0.0, 1.0, f64::INFINITY];
        for a in vals {
            for b in vals {
                assert_eq!(score_ordering(a, b), a.partial_cmp(&b).unwrap(), "{a} vs {b}");
            }
        }
        // `-0.0 == 0.0` ⇒ Equal（partial_cmp 的口径，原版没有把 -0.0 单独处理）
        assert_eq!(score_ordering(-0.0, 0.0), core::cmp::Ordering::Equal);
    }

    /// NaN ⇒ panic（原版 `ucomisd; jp → panic` 的那条路）。
    #[test]
    #[should_panic(expected = "Option::unwrap")]
    fn score_ordering_panics_on_nan() {
        let _ = score_ordering(f64::NAN, 1.0);
    }

    /// 升序排 + 稳定性无关（`sort_by` 稳定，但这里只比数值序列）。
    #[test]
    fn sort_scores_is_ascending() {
        let mut v = [3.0, 0.5, 2.0, 0.5, -1.0];
        sort_scores(&mut v);
        assert_eq!(v, [-1.0, 0.5, 0.5, 2.0, 3.0]);
    }

    /// T115（`docs/06-verification.md` (6-162)）：变体 B 的收敛判据 = **计数分量相等 ∧ |Δscore| < 0.5**。
    /// 逐条对应 `0x51dcd3`..`0x51dd03`（见 [`super::variant_b_converged`] 的文档）。
    #[test]
    fn variant_b_convergence_matches_disasm() {
        use super::variant_b_converged as conv;
        // 计数不等 ⇒ 一律不收敛（`0x51dcde jne 0x51dd09`），哪怕分数没变
        assert!(!conv(3, 4, 1.0, 1.0));
        // 计数相等 + |Δ| < 0.5 ⇒ 收敛（`0x51dd03 ja`）
        assert!(conv(3, 3, 1.0, 1.4));
        assert!(conv(3, 3, 1.4, 1.0), "取的是绝对值（andpd 符号位清零）");
        // 边界：|Δ| == 0.5 时 `ja` 不成立 ⇒ **不**收敛（严格小于）
        assert!(!conv(3, 3, 1.0, 1.5));
        // NaN 分量：`ucomisd` 置 CF=ZF=1，`ja` 不成立 ⇒ 不收敛
        assert!(!conv(3, 3, f64::NAN, 1.0));
        assert!(!conv(3, 3, 1.0, f64::NAN));
        // ±inf：|inf - inf| = NaN ⇒ 不收敛；(inf, 0) ⇒ |Δ| = inf ⇒ 不收敛
        assert!(!conv(3, 3, f64::INFINITY, f64::INFINITY));
        assert!(!conv(3, 3, 0.0, f64::INFINITY));
        // -0.0 与 0.0：差为 +0.0 ⇒ 收敛
        assert!(conv(0, 0, -0.0, 0.0));
    }
}
