//! 原版 `math_function.rs`。文本由 [`MathFunction::new`]（Linux `0x4ed670`）
//! 经过正则匹配、片段解析、相邻词元改写、波兰式转换得到前缀序列。
//! 求值 `0x4eb9d0` 消费这条序列。见 `docs/03-function-language.md`。

use crate::_scaffold::function_math;
use crate::function_token::{FunctionToken, TOKEN_PATTERN};
use crate::polish_notation_converter::PolishNotationConverter;
use crate::Function;
#[cfg(test)]
use crate::Function::*;
use crate::function_token::FunctionToken::*;
use crate::Token;
use regex::Regex;

pub use crate::_scaffold::token::{is_printable, to_text, try_to_text, InvalidToken};

pub const CONST_DECIMALS: usize = 2;

pub fn const_text(value: f64) -> String {
    format!("{value:.CONST_DECIMALS$}")
}

// ---------------------------------------------------------------------------
// 1. MathFunction::new 的分词与相邻词元改写
// ---------------------------------------------------------------------------

fn normalize(mut text: String) -> String {
    text.make_ascii_lowercase();
    // 0x4ed7ed 和 0x4ed850 均调用同一 replace::<&str> 特化。
    text.replace("pi", "n").replace("π", "n")
}

/// 诊断用的原始词元投影。`-` 仍是二元减，隐式乘号尚未插入。
pub fn lex(text: &str) -> Vec<Token> {
    let text = normalize(text.to_owned());
    Regex::new(TOKEN_PATTERN)
        .expect("original token regex")
        .find_iter(&text)
        .filter_map(|m| FunctionToken::new(m.as_str()))
        .collect()
}

/// 文本 → 前缀 token。所有调用者与原版类型入口共用一次转换。
pub fn parse(text: &str) -> Vec<Token> {
    MathFunction::new(text.to_owned()).into_tokens()
}

// ---------------------------------------------------------------------------
// 3. 求值
// ---------------------------------------------------------------------------

/// `sqrt`：**就是 `sqrtsd`**（二进制 `0x4ebb26`：`xorps xmm0,xmm0` + `sqrtsd`）。
///
/// 不要特判负数：`sqrtsd` 对负数给的是**负 NaN**（`fff8000000000000`），
/// 而 `f64::NAN` 是正 NaN（`7ff8000000000000`）。逐位对拍 `docs/06-verification.md` (6-30)：
/// `sqrt(-1) → fff8000000000000`。
fn m_sqrt(x: f64) -> f64 {
    x.sqrt()
}

/// 弦长：游戏用的是 `sqrt(a*a + b*b)`，不是真正的 `hypot`。
pub(crate) fn m_hypot(a: f64, b: f64) -> f64 {
    m_sqrt(a * a + b * b)
}

/// 除法：**就是 `divsd`**（二进制 `0x4ebb4e`：`divsd xmm5,xmm3`）。
///
/// 过去的特判（`b == 0` 时自己拼 `±inf` / `NaN`）是照搬上游 Python 参照实现
/// （Python 除零要抛异常，必须自己拼）；IEEE 的 `divsd` 本来就给
/// `1/0 = +inf`、`1/-0 = -inf`、`0/0 = -NaN`，逐位比特判更准
/// （特判把 `0/0` 拼成**正** NaN，而 `divsd` 给 `fff8000000000000`）。
fn m_div(a: f64, b: f64) -> f64 {
    a / b
}

/// 幂。Linux 原版经 `0x9bc278` 导入 `pow@GLIBC_2.2.5`。
fn m_pow(a: f64, b: f64) -> f64 {
    function_math::pow(a, b)
}

/// `log10`：**就是 libm 的 `log10`**（二进制 tag 10 → GOT `0x9bc270` = `log10`）。
///
/// ⚠️ 2026-11 更正（`docs/06-verification.md` (6-30)，unicorn 逐位）：`log(0) = -inf`、`log(-0.0) = -inf`、
/// `log(-1) = NaN`。旧版本这里写的是「`v <= 0` → NaN」，来源是
/// `analysis/emu.py` 把导入映射到 **python 的 `math`**——python 对 `log10(0)`
/// 是**抛异常**、被 `_safe` 兜成 NaN；真 libm 是**返回 `-inf`**。
/// 也就是说那一条是 **oracle 的假象**，不是二进制的行为。
pub(crate) fn m_log10(v: f64) -> f64 {
    function_math::log10(v)
}

/// 自然对数：同 [`m_log10`]（tag 11 → GOT `0x9bbec0` = libm `log`）。
pub(crate) fn m_ln(v: f64) -> f64 {
    function_math::ln(v)
}

/// 前缀序列求值。`dy` 在游戏里永远传 0。
pub fn eval(tokens: &[Token], x: f64, y: f64, dy: f64) -> f64 {
    MathFunction::evaluate_recursive(tokens, &mut 0, x, y, dy)
}

// ---------------------------------------------------------------------------
// T108（docs/06-verification.md (6-156)）：`math_function::FunctionRandomizer` —— **分母外**源码函数
// ---------------------------------------------------------------------------
//
// 归属/地址（预注册 fixtures/denom_drawers_math_plan.txt §1；linux 地址见 sym_match.tsv +
// 本轮 `addr_probe fde` 现取的 FDE 范围）：
//
// | 原版函数 | Android 2.0.60 arm64 `.symtab` | Linux x86-64 `.eh_frame` |
// |---|---|---|
// | `FunctionRandomizer::adjust_tokens` | `0x447390`（620 B） | `0x4ee0e0`..`0x4ee393`（0x2b3） |
// | `FunctionRandomizer::mutate_function` | `0x4475fc`（704 B） | `0x4ee3a0`..`0x4ee712`（0x372） |
// | `FunctionRandomizer::create_random_region` | `0x448160`（784 B） | `0x4ef020`..`0x4ef390`（0x370） |
//
// 三条体内 `panic::Location` = 0（T105 观测）⇒ 结构上进不了 527 分母。
// `docs/02` §17 记的"token 级随机化属于 math_function"由此三条 arm64 真名钉死（此前只有
// `mutate_fine_tune` 一条有 Location 锚 `math_function.rs:452`，那一条已在 527 分母里）。
//
// 线程 RNG 按指定 ChaCha key 对拍。见 tools/ai_gen_parity.py 与 docs/13-ai.md。

/// `adjust_tokens` 的**每-tag 权重表**（`int32 × 20`，`.rodata` `0x1c47d0`，**逐位**）。
///
/// 读法：`0x4ee120 mov r9,[rax+r8]`（token 的 tag）→ `0x4ee124 add r14d,[r10+r9*4]`
/// （`r10` = `0x1c47d0`，步长 4）。表值（本轮实读 80 字节）：
///
/// ```text
/// tag:    0   1   2   3   4   5   6   7   8   9  10  11  12  13  14  15  16  17  18  19
/// arity: -1  -1  -1  +1  +1   0  +1  +1  +1   0   0   0   0   0   0   0   0  -1  -1  -1
/// ```
///
/// ⇒ `Σ = #二元算子 − #操作数 − #括号`，`缺失操作数 + 1 = 1 + Σ`。
/// 复算：读 `.reference/steam/2026-08-28/libgraphwarrust.so` 的 `0x1c47d0` 80 字节
/// （`ff ff ff ff` ×3 后接 17 个 int32）。
pub const TOKEN_ARITY: [i32; 20] =
    [-1, -1, -1, 1, 1, 0, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, -1, -1, -1];

/// `adjust_tokens` 里常量 token 的取值系数：`.rodata` 槽 `0x19f758` 的 8 字节
/// `66 66 66 66 66 66 24 40` = `0x4024666666666666` = **`10.2`**（`mulsd` @ `0x4ee26e`）。**逐位**
pub const ADJUST_CONST_RANGE: f64 = 10.2;

/// 线程 RNG 的输入边界。一次符号或类别抽样耗一个 u32，索引耗连续两个。
pub trait FunctionRng {
    fn word(&mut self) -> u32;
    fn index(&mut self) -> usize;
    fn normal(&mut self, mean: f64, sigma: f64) -> f64;
}

/// `0x4ee3a0` 经引用读取模式字节。`0x4ef020` 和 `0x4ee0e0` 按值接收。
#[repr(transparent)]
#[derive(Clone, Copy, Debug, Default)]
pub struct FunctionRandomizer {
    pub diff_eq: bool,
}

impl FunctionRandomizer {
    /// Linux `0x4ee0e0`。`0x4ee124` 在第一棵完整前缀树末尾直接跳到
    /// `0x4ee320` 截断。只有读完整个向量后仍欠操作数才消费随机字。
    pub fn adjust_tokens(self, mut tokens: Vec<Token>, rng: &mut impl FunctionRng) -> Vec<Token> {
        let mut missing = 1i32;
        for (i, t) in tokens.iter().enumerate() {
            missing += TOKEN_ARITY[t.tag() as usize];
            if missing == 0 {
                tokens.truncate(i + 1);
                return tokens;
            }
        }
        for _ in 0..missing {
            tokens.push(match rng.word() % 50 {
                0..=24 => CONST(rng.normal(0.0, ADJUST_CONST_RANGE)),
                42..=49 if self.diff_eq => VAR_Y,
                _ => VAR_X,
            });
        }
        tokens
    }

    /// Linux `0x4ef020`。长度按正态抽样后向零截断，负值产生空区域。
    pub fn create_random_region(self, rng: &mut impl FunctionRng) -> Vec<Token> {
        let len = rng.normal(10.0, 5.0) as i32;
        (0..len).map(|_| self.draw_token(rng)).collect()
    }

    /// Windows RVA `0x307e0`，通过引用读取模式。三个阶段消费同一条字流。
    /// Linux 缺槽分支 `0x51b90f / 0x51b923 / 0x51b95c` 也依次执行这三步。
    /// 返回对象只有一个 Vec，外层采用 MathFunction 是按评分调用方推断的。
    pub fn create_random_function(&self, rng: &mut impl FunctionRng) -> MathFunction {
        let region = self.create_random_region(rng);
        let tokens = self.adjust_tokens(region, rng);
        MathFunction { tokens: Self::mutate_fine_tune(tokens, rng) }
    }

    pub(crate) fn draw_token(self, rng: &mut impl FunctionRng) -> Token {
        let tag = self.draw_tag(rng.word());
        if tag == Function::Const {
            CONST(rng.normal(0.0, ADJUST_CONST_RANGE))
        } else {
            Token::op(tag)
        }
    }

    pub(crate) fn draw_tag(self, word: u32) -> Function {
        match word % 85 {
            0..=10 => Function::Const,
            11..=16 => Function::VarX,
            17..=20 if self.diff_eq => Function::VarY,
            17..=20 => Function::VarX,
            21..=30 => Function::Add,
            31..=35 => Function::Sub,
            36..=46 => Function::Mul,
            47..=53 => Function::Divide,
            54..=55 => Function::Pow,
            56 => Function::Sqrt,
            57 => Function::Log,
            58 => Function::Ln,
            59..=64 => Function::Exp,
            65..=71 => Function::Abs,
            72..=78 => Function::Sin,
            79..=83 => Function::Cos,
            _ => Function::Tan,
        }
    }

    /// Linux `0x4ee720`。无可选叶子时原样返回，也不取索引。
    pub fn mutate_fine_tune(mut tokens: Vec<Token>, rng: &mut impl FunctionRng) -> Vec<Token> {
        let leaves = tokens.iter().enumerate()
            .filter(|(_, t)| matches!(t, VAR_X | VAR_Y | CONST(_)));
        let count = leaves.clone().count();
        if count == 0 {
            return tokens;
        }
        let (i, leaf) = leaves.into_iter().nth(rng.index() % count).unwrap();
        if let CONST(value) = *leaf {
            tokens[i] = CONST(if (rng.word() as i32) < 0 {
                rng.normal(0.0, ADJUST_CONST_RANGE)
            } else {
                value * (1.0 + rng.normal(0.0, 1.0))
            });
        } else {
            let c = rng.normal(0.0, ADJUST_CONST_RANGE);
            let op = if (rng.word() as i32) >= 0 {
                ADD
            } else if (rng.word() as i32) >= 0 {
                DIVIDE
            } else {
                MULTIPLY
            };
            tokens.splice(i..i, [op, CONST(c)]);
        }
        tokens
    }

    /// Linux `0x4ee3a0`。`0x4ee44b` 先看符号位，微调臂直接返回。
    /// 另一臂生成替换区域，再选半开区间，允许 start == end。
    pub fn mutate_function(&self, tokens: Vec<Token>, rng: &mut impl FunctionRng) -> Vec<Token> {
        if (rng.word() as i32) < 0 {
            Self::mutate_fine_tune(tokens, rng)
        } else {
            self.replace_region(tokens, rng)
        }
    }

    /// `mutate_function` 的另一条分支。0x4ee50a 和 0x4ee533 各取一个 u64。
    pub(crate) fn replace_region(self, mut tokens: Vec<Token>, rng: &mut impl FunctionRng) -> Vec<Token> {
        let replacement = if tokens.len() < 20 {
            self.create_random_region(rng)
        } else {
            Vec::new()
        };
        if tokens.is_empty() {
            tokens = replacement;
        } else {
            let first = rng.index() % tokens.len();
            let end = first + rng.index() % (tokens.len() - first);
            tokens.splice(first..end, replacement);
        }
        self.adjust_tokens(tokens, rng)
    }
}

pub(crate) use m_hypot as hypot;

// ---------------------------------------------------------------------------
// 4. `math_function::MathFunction` —— 原版那个**类型**本身
// ---------------------------------------------------------------------------
//
// `parse` 和 `eval` 是本仓库的便捷入口。Android 与 Mac 的符号均将构造、
// 递归求值和下列两条方法放在 MathFunction 上。
//
// | 真名 | Linux x86-64 FDE | 字节 | panic::Location |
// |---|---|---|---|
// | `MathFunction::remove_offset` | `0x4eb830`..`0x4eb920` | 240 | `src/math_function.rs:52:43` / `:53:43` |
// | `MathFunction::to_string_recursive` | `0x4ec160`..`0x4ed66e` | 5 390 | `src/math_function.rs:285:28` |
//
// **两条的接收者是同一个布局**（这是"它们是同一个类型的方法"的硬证据）：
//
// ```text
// 4eb83b  mov  rbx,[rdi+0x10]   ; remove_offset 的 self（rdi）→ len @ +0x10
// 4eb860  mov  r12,[r14+8]      ;                                ptr @ +0x8
// 4ec17b  cmp  0x10(%rsi),%rcx  ; to_string_recursive 的 self（rsi，rdi 被 sret 占）→ len @ +0x10
// ```
//
// 本构建的 `Vec<T>` 布局正好是 `{cap@+0, ptr@+8, len@+0x10}` —— `analysis/gwemu.py` 的
// `make_vec()` 就是按下标 `0/8/16` 写的，而它直调 `0x4eb830` / `0x4eb9d0` / `0x3c2530`
// 都能跑通（`docs/06-verification.md` (6-125.4b)、T79）。⇒ 原版这个类型**与 `Vec<Token>` 同布局**，
// 我方直接以 `Vec<Token>` 承接，不另造字段（多造一个 `cap` 语义就变了）。

/// 原版 `math_function::MathFunction`。转换器的 output 成为唯一的前缀向量。
#[derive(Debug, Clone, Default, PartialEq)]
#[repr(transparent)]
pub struct MathFunction {
    pub(crate) tokens: Vec<Token>,
}

/// 一元算子集合 = 二进制 `0x4ebc45 mov eax,0x1fe20` + `0x4ebc4a bt rax,rbp` 的**立即数位掩码**
/// （bit{5,9,10,11,12,13,14,15,16} = `NEG`/`SQRT`/`LOG`/`LN`/`EXP`/`ABS`/`SIN`/`COS`/`TAN`）。
fn is_unary_tag(tag: Token) -> bool {
    matches!(
        tag,
        UNARY_MINUS | SQRT | LOG | LN | EXP | ABS | SIN | COS | TAN
    )
}

/// 叶子集合 = 二进制 `0x4ebc50 mov eax,0xe0007` + `0x4ebc55 bt rax,rbp` 的立即数位掩码
/// （bit{0,1,2,17,18,19} = `VAR_X`/`VAR_Y`/`VAR_DY`/`CONST`/`LEFT_BRACKET`/`RIGHT_BRACKET`）。
///
/// ⇒ 剩下的 tag 只有 5 个（`ADD`/`SUB`/`MUL`/`DIV`/`POW`）走二元臂，
/// 括号是**叶子**（不配对、不被剥掉），含变量不折。
fn is_leaf_tag(tag: Token) -> bool {
    matches!(
        tag,
        VAR_X | VAR_Y | VAR_DY | CONST(_) | LEFT_BRACKET | RIGHT_BRACKET
    )
}

impl MathFunction {
    /// Linux `0x4ed670`、Android `0x446c4c`。空向量在 `0x4edd0d` 跳过递归。
    pub fn new(text: String) -> Self {
        let input = Self::create_regular_notation_tokens(text);
        Self { tokens: PolishNotationConverter::to_polish_notation(input) }
    }

    /// 四版 Mac 的 Map<Matches, _> 都保留本方法名。两个 2.0.60 切片在
    /// 0x8f801 / 0xb8370 释放 Regex，然后才进入 reorder_recursive。
    /// 将相邻词元改写归到本方法是根据临时对象寿命作的推断。
    fn create_regular_notation_tokens(text: String) -> Vec<Token> {
        let text = normalize(text);
        let regex = Regex::new(TOKEN_PATTERN).unwrap();
        // Linux 0x4ed9f5 先收集整组切片。0x4eda69 逐个构造，0x4edae1 才过滤 tag 20。
        let fragments: Vec<_> = regex.find_iter(&text).map(|m| m.as_str()).collect();
        let tokens: Vec<_> = fragments.into_iter().map(FunctionToken::new).collect();
        let raw: Vec<_> = tokens.into_iter().flatten().collect();

        let mut input = Vec::new();
        let Some(&first) = raw.first() else { return input };
        // 0x4edb5f..0x4edb75，首位的减号单独处理。
        input.push(if first == SUBTRACT { UNARY_MINUS } else { first });
        for pair in raw.windows(2) {
            // 0x4edde3 从原始数组读相邻两项。左边是 3..=16 或 18 时还缺操作数。
            let previous = pair[0].tag();
            let mut next = pair[1];
            if (3..=16).contains(&(previous as u64)) || previous == Function::LeftBracket {
                if next == SUBTRACT {
                    next = UNARY_MINUS; // 0x4ede28
                }
            } else if (0x7fe27_u64 >> next.tag() as u64) & 1 != 0 {
                // 0x4ede40..0x4ede69，左边 x/y/y'/常量/右括号，右边可开始一个项。
                input.push(MULTIPLY);
            }
            input.push(next);
        }
        input
    }

    pub fn from_tokens(tokens: Vec<Token>) -> Self {
        Self { tokens }
    }

    pub fn from_text(text: &str) -> Self {
        Self::new(text.to_owned())
    }

    pub fn tokens(&self) -> &[Token] {
        &self.tokens
    }

    pub fn into_tokens(self) -> Vec<Token> {
        self.tokens
    }

    pub fn len(&self) -> usize {
        self.tokens.len()
    }

    pub fn is_empty(&self) -> bool {
        self.tokens.is_empty()
    }

    /// Windows RVA 0x2f4f0 到 0x2f507，先把游标置零，再求一棵子树。
    pub fn evaluate(&self, x: f64, y: f64, dy: f64) -> f64 {
        Self::evaluate_recursive(&self.tokens, &mut 0, x, y, dy)
    }

    /// Windows RVA 0x2f520。返回新向量，不改原函数，忽略首棵树后面的词元。
    pub fn simplify(&self) -> Self {
        Self { tokens: Self::simplify_recursive(&self.tokens, &mut 0) }
    }

    /// Windows RVA 0x2c920。先在开头插入 ADD，再追加常数。
    /// 0x2c95f 和 0x2c983 之间可以再次扩容。输入不完整时，常数可能
    /// 被原有子树消费，不能把常数与原树交换。
    pub fn add_offset(&mut self, offset: f64) {
        self.tokens.insert(0, ADD);
        self.tokens.push(CONST(offset));
    }

    /// Linux `0x4eb9d0`、Android `0x4452d4`。只消费从 `i` 开始的一棵前缀子树。
    /// 越过结尾返回正零且不改游标。原版按 `0x1fe20` 与 `0xe0007` 分别判一元和叶子，
    /// 其余先左后右。这里用切片借用原版 Vec 内容，避免热路径复制。
    pub fn evaluate_recursive(tokens: &[Token], i: &mut usize, x: f64, y: f64, dy: f64) -> f64 {
        let Some(token) = tokens.get(*i) else { return 0.0 };
        *i += 1;
        let (left, right) = if is_unary_tag(*token) {
            (Self::evaluate_recursive(tokens, i, x, y, dy), 0.0)
        } else if is_leaf_tag(*token) {
            (0.0, 0.0)
        } else {
            let left = Self::evaluate_recursive(tokens, i, x, y, dy);
            let right = Self::evaluate_recursive(tokens, i, x, y, dy);
            (left, right)
        };

        // 0x4ebab7 使用带变量值的专用跳表。其余与常量折叠共用算子语义。
        match *token {
            VAR_X => x,
            VAR_Y => y,
            VAR_DY => dy,
            _ => Self::evaluate_token(token, left, right),
        }
    }

    /// 原版 `MathFunction::remove_offset`（ELF vaddr **`0x4eb86a`**，arm64 同名符号）。
    ///
    /// ⚠️ **边界（N4）**：`0x4eb86a` **不是** `.eh_frame` 的 FDE 起点，它落在
    /// `0x4eb868 add eax,-3`（3 字节 `83 C0 FD`）的**最后 1 个字节**上 —— 也就是说
    /// Ghidra 的这个 funcstart 是**切出来的**（偏移错位，不是函数头）。真函数边界 =
    /// FDE **`0x4eb830`..`0x4eb920`（`0xf0` = 240 B）**，本实现按 FDE 全范围落。
    /// （`tools/addr_probe.py fde 0x4eb86a` 会打印 `note NOT an FDE function start`。）
    ///
    /// **语义（一句话）**：反复剥掉最外层的 `± CONST` —— 即把
    /// `(+ <expr> <const>)` / `(- <expr> <const>)` 化简成 `<expr>`，直到剥不动为止。
    /// 名字里的 "offset" 就是"函数图整体的常数偏移"。
    ///
    /// 指令锚（x86-64 Linux，逐条；`tools/addr_probe.py dis 0x4eb830`）：
    ///
    /// ```text
    /// 4eb83b  mov  rbx,[rdi+0x10]              ; rbx = len（Vec 的 len 在 +0x10）
    /// 4eb83f  test rbx,rbx ; je 4eb8ed         ; 空 ⇒ 直接返回（循环条件 len != 0）
    /// 4eb84b..4eb852  rbp = len*16 - 16        ; rbp = 最后一个元素的字节偏移
    /// 4eb860  mov  r12,[r14+8]                 ; r12 = ptr（元素基址）
    /// 4eb864  mov  eax,[r12]                   ; eax = tag[0]（读低 32 位）
    /// 4eb868  add  eax,-3 ; cmp eax,2 ; jae    ; ⇒ tag[0] ∈ {3,4} = ADD / SUB，否则返回
    /// 4eb870  mov  qword [rsp],1               ; n = 1（从**第 2 个** token 开始试算）
    /// 4eb878..4eb87e  xorps xmm0/xmm1/xmm2     ; x = y = dy = 0
    /// 4eb887  call 0x4eb9d0                    ; evaluate_recursive：返回值丢弃，只读回 n
    /// 4eb88c  mov  r13,[rsp]                   ; r13 = n（试算消费到的下标）
    /// 4eb890  lea  rax,[rbx-1] ; cmp rax,r13 ; jne
    ///                                          ; ⇒ 要求 n == len-1：中间那一段**恰好是一个完整表达式**
    /// 4eb899  cmp  dword [r12+rbp],0x11 ; jne  ; ⇒ 末 token 必须是 tag 17 = CONST
    /// 4eb8c0  call r15 (memmove, 0 字节)       ; Vec::remove(n) —— n == len-1 ⇒ 就是 pop_back
    /// 4eb8c3  mov  [r14+0x10],r13              ; len = n = len-1
    /// 4eb8cc..4eb8d8  call r15 (memmove)       ; Vec::remove(0)：整段左移一个元素
    /// 4eb8db  add  rbp,-0x20 ; 4eb8df add rbx,-2 ; 4eb8e3 mov [r14+0x10],rbx
    /// 4eb8e7  jne  4eb860                      ; len -= 2，非 0 就再来一轮
    /// ```
    ///
    /// 两条 panic 臂（`0x4eb8fc` / `0x4eb90d`，对应 Location `math_function.rs:52:43` /
    /// `:53:43`）是 `Vec::remove` 的越界检查；因为 `n == len-1` 且 `n >= 1`（n 从 1 起只增），
    /// 两条都**不可达**（等价于我方的 `pop()` + `remove(0)`，不 panic）。
    ///
    /// 证据档 = **逐位**：`docs/06-verification.md` (6-125.4b) 用 unicorn 直调真函数给出的输入输出表
    /// （`[ADD,VAR_X,C(3)] -> [VAR_X]`、`[SUB,ADD,VAR_X,C(3),C(1)] -> [VAR_X]`、
    /// `[MUL,VAR_X,C(3)] -> 原样` …）逐行复现；本文件 `remove_offset_tests` 里的期望值全部来自那张表。
    ///
    /// `parse` 的结果不含括号。直接传入括号 tag 时，递归求值器在消费它后进入
    /// `0x4ebbac` 错误分支，详见 `tools/math_function_oracle.py` 的游标对照。
    pub fn remove_offset(&mut self) {
        let mut len = self.tokens.len(); // 4eb83b
        while len != 0 {
            // 4eb83f（首次）+ 4eb8e7（jne 回跳）
            let first = self.tokens[0]; // 4eb864
            if !matches!(first, ADD | SUBTRACT) {
                return; // 4eb868 add -3 / cmp 2 / jae
            }
            let mut n = 1usize; // 4eb870
            Self::evaluate_recursive(&self.tokens, &mut n, 0.0, 0.0, 0.0); // 4eb878..4eb887（返回值丢弃）
            if n != len - 1 {
                return; // 4eb890..4eb897
            }
            if !matches!(self.tokens[len - 1], CONST(_)) {
                return; // 4eb899（读的是 tag 的低 32 位）
            }
            self.tokens.pop(); // 4eb8c0 + 4eb8c3：remove(len-1)
            self.tokens.remove(0); // 4eb8cc..4eb8e3：remove(0)
            len = self.tokens.len(); // 4eb8db / 4eb8df / 4eb8e3：len -= 2
        }
    }

    /// `MathFunction::evaluate_token`（Linux **`0x4eb920`**..`0x4eb9cb` = 171 B /
    /// arm64 `0x44520c` = 200 B）：**per-tag 常量算子分派**，`a`/`b` 为两个 f64 操作数。
    ///
    /// `simplify_recursive` 折叠时调用此函数。下表位于 `0x1c3c24`，
    /// 递归求值器内联的另一张表位于 `0x1c3c6c`，变量分支读实参。
    ///
    /// ```text
    /// tag  3 ADD  -> 0x4eb965 addsd xmm0,xmm1
    /// tag  4 SUB  -> 0x4eb94f subsd xmm0,xmm1
    /// tag  5 NEG  -> 0x4eb975 xorps xmm0,[0x19e690]（= -0.0 掩码，翻符号位）
    /// tag  6 MUL  -> 0x4eb985 mulsd
    /// tag  7 DIV  -> 0x4eb96a divsd
    /// tag  8 POW  -> 0x4eb990 jmp [GOT 0x9bc278] = libm pow
    /// tag  9 SQRT -> 0x4eb95a sqrtsd
    /// tag 10 LOG  -> 0x4eb98a jmp [GOT 0x9bc270] = libm log10
    /// tag 11 LN   -> 0x4eb949 jmp [GOT 0x9bbec0] = libm log
    /// tag 12 EXP  -> 0x4eb954 jmp [GOT 0x9bbeb8] = libm exp
    /// tag 13 ABS  -> 0x4eb97d andps xmm0,[0x19c050]（清符号位）
    /// tag 14 SIN  -> 0x4eb943 jmp [GOT 0x9bc260] = libm sin
    /// tag 15 COS  -> 0x4eb95f jmp [GOT 0x9bc268] = libm cos
    /// tag 16 TAN  -> 0x4eb93d jmp [GOT 0x9bc258] = libm tan
    /// tag 17 CONST-> 0x4eb96f movsd xmm0,[rdi+8]（= 该 token 自己的 value）
    /// tag 0/1/2  -> 0x4eb939 xorps xmm0,xmm0 ⇒ 0.0
    /// tag ≥ 18   -> panic（`cmp rax,0x11` + `ja 0x4eb996`）
    /// ```
    ///
    /// ⚠️ 形参 `rdi` 是 **`&Token`**（不是 `&Function`）：tag 在 `[rdi]`、value 在 `[rdi+8]`。
    /// 值级对拍：`fixtures/simplify_truth.tsv` 里 `libm` 列非空的那些行
    /// 就是经由本函数的 `pow`/`exp`/`log`/`log10`/`sin`/`cos`/`tan` 臂。
    ///
    /// `tag ≥ 18` 的 panic 文本是 `.rodata` `0x1a24a2` = **`"Invalid token "`**，
    /// `panic::Location` 槽 `0x95fe90`（addend `0x1b52cd`）—— 与
    /// [`MathFunction::simplify_recursive`] 里那份**内联副本**的 panic 臂是**同一个 Location**
    /// 两个分派复用同一个 match 是推断，原始调用签名未知
    /// （详见 `simplify_recursive` 的注释与 `docs/06-verification.md` (6-169.3)）。
    pub fn evaluate_token(t: &Token, a: f64, b: f64) -> f64 {
        match *t {
            VAR_X | VAR_Y | VAR_DY => 0.0,
            ADD => a + b,
            SUBTRACT => a - b,
            UNARY_MINUS => -a,
            MULTIPLY => a * b,
            DIVIDE => m_div(a, b),
            POW => m_pow(a, b),
            SQRT => m_sqrt(a),
            LOG => m_log10(a),
            LN => m_ln(a),
            EXP => function_math::exp(a),
            ABS => a.abs(),
            SIN => function_math::sin(a),
            COS => function_math::cos(a),
            TAN => function_math::tan(a),
            CONST(value) => value,
            // 简化器跳过括号叶子。递归求值器直接收到括号时命中此分支。
            LEFT_BRACKET | RIGHT_BRACKET => panic!("Invalid token {t:?}"),
        }
    }

    /// `MathFunction::simplify_recursive`（Linux **`0x4ebbe0`**..`0x4ec154` = 1396 B /
    /// arm64 `0x44552c` = 1292 B）：**纯常量折叠**，把前缀 token 流里的纯常量子表达式
    /// 压成一个 `CONST`。
    ///
    /// 名字档位：**观测**（`docs/06-verification.md` (6-167)，R1 三构建名字多重集一致 + G1 尺寸闸门 0.98）；
    /// 行为档位：**逐位**（`fixtures/simplify_truth.tsv` 104/104 条 token 流与
    /// `value.to_bits()` 逐位相同 + 消费计数相同，见 `docs/06-verification.md` (6-169)）。
    ///
    /// ## ABI（从序言读出，不是猜）
    ///
    /// ```text
    /// 0x4ebbee mov rbx,rdi                    ; rdi = sret &mut Vec<Token>
    /// 0x4ebc0c mov rax,[rdx]                  ; rdx = &mut usize（消费计数，读-改-写）
    /// 0x4ebc0f cmp rax,[rsi+0x10] / 0x4ebc19 mov rcx,[rsi+8]
    ///                                         ; rsi = &Vec<Token>：len@+0x10、ptr@+8
    ///                                         ; ⇒ 不是 &[Token]（切片的 len 在 +8）
    /// ```
    /// `Token` = `{tag:u64@+0, value:f64@+8}`（16 B），与 [`crate::Token`] 同布局。
    ///
    /// ## 控制流（逐条指令锚）
    ///
    /// ```text
    /// 0x4ebc13 jae 0x4ebc9b   ; *i >= len ⇒ 返回**空** Vec（不消费、不推进 i）
    /// 0x4ebc3f inc rax / 0x4ebc42 mov [rdx],rax   ; 先消费再递归（前缀序）
    /// 0x4ebc4a bt 0x1fe20,rbp  jb 0x4ebcba        ; 一元集合 ⇒ 一元臂
    /// 0x4ebc55 bt 0xe0007,rbp  jae 0x4ebd87       ; 叶子集合 ⇒ 叶子臂；否则二元臂
    /// 0x4ebcba call 0x4ebbe0                      ; 一元：先递归子式
    /// 0x4ebcc9 cmp r12,1 / 0x4ebcd4 cmp [r14],0x11 ; 子式 len==1 且 tag==CONST
    /// 0x4ebcef lea rcx,[rip-0x328042] @0x1c3cb4   ; 一元折叠 = 内联的 evaluate_token(·,·,0.0)
    /// 0x4ebd08..0x4ebd82                           ; 非折：push(op) 后 extend(子式)
    /// 0x4ebd87 / 0x4ebda2 call 0x4ebbe0 ×2         ; 二元：左、右各递归一次
    /// 0x4ebdb2..0x4ebdca cmp …,0x11 ×2             ; 两侧都必须是单 CONST
    /// 0x4ebde3 call 0x4eb920                       ; = evaluate_token(op, 左值, 右值)
    /// 0x4ebe11 mov qword [rax+rcx],0x11 / 0x4ebe1f movsd [rax+rcx+8],xmm0  ; 写回一个 CONST
    /// 0x4ebe2d..0x4ebef0                           ; 非折：push(op) + extend(左) + extend(右)
    /// ```
    ///
    /// ## 为什么一元臂要写成 `evaluate_token(&t, v, 0.0)`
    ///
    /// 一元折叠那段是**另一张**跳表 `0x1c3cb4`（18 项），它的 9 个可达臂就是
    /// `NEG/SQRT/LOG/LN/EXP/ABS/SIN/COS/TAN`；剩下 9 个**不可达**臂是
    /// `VAR_*`→0.0、`ADD`→`a+0.0`、**`SUB`→`a`**、`MUL`→`a*0.0`、`DIV`→`a/0.0`、
    /// **`POW`→`1.0`**、`CONST`→原 value。这 9 条恰好是「把 `evaluate_token` 的第二实参
    /// 固定成常量 `0.0`」之后 LLVM **合法折掉的**那几条（`a-0.0`→`a`、`pow(a,0.0)`→`1.0`，
    /// 而 `a+0.0`/`a*0.0`/`a/0.0` 折不掉所以留着 `addsd/mulsd/divsd`），
    /// 而且它的 panic 臂与 `evaluate_token` 的 panic 臂**同一个 `panic::Location`**
    /// ⇒ 源码层**只有一个** match（`evaluate_token`），一元路径传 `b = 0.0`，
    /// 两个调用点里被内联的是常量实参那个。**所以这里不另抄一张表**——
    /// 抄了就会在 9 个不可达臂上编出无依据的语义。
    ///
    /// ## 生态：**AI 进化器专用，玩家的解析/求值路径不调它**
    ///
    /// 全 `.text` 的 `call rel32` 到本函数共 **7 处** = `0x4ebcbf`/`0x4ebd92`/`0x4ebda2`
    /// 三条**自递归** + `0x51b993`/`0x51bdd7`（都在
    /// `GraphwarFunctionEvolutionator::calculate_functions` 体内）
    /// + `0x51d3c5`/`0x51e564`（都在 `calculate_functions_old` 体内），
    /// 函数指针槽/取址：**0**。两个外部调用者的**函数入口地址**与 FDE 见
    /// `fixtures/callgraph_roles_control.tsv:351/352` 与 `docs/06-verification.md` (6-169.5)
    /// （⚠️ 这里**故意不写**那两个函数入口的裸地址：`tools/function_coverage.py` 的 P2
    /// 会把"注释里提到的地址"当成"我方有该函数的实现"，写了会**假抬**两条 F1 ——
    /// 本轮实测过，见 `docs/06-verification.md` (6-169.7)）。
    /// ⇒ 解析器（`0x4ed670`）与求值器（`0x4eb9d0`）的 FDE 内都没有到本函数的调用；
    /// 玩家输入 `2*3+1` **不会**变成 `CONST(7.0)`
    /// （`docs/06-verification.md` (6-125.4a) 的值级读数：真解析器对 `2*3+1` 给 5 个 token，一个没折）。
    /// ⇒ **不要**把它接到 [`parse`] 之后（那是把观测档的猜想当结论）。
    pub fn simplify_recursive(tokens: &Vec<Token>, i: &mut usize) -> Vec<Token> {
        let mut out: Vec<Token> = Vec::new();
        // 0x4ebc13 jae：序列已耗尽 ⇒ 空 Vec（**不**消费）
        if *i >= tokens.len() {
            return out;
        }
        let t = tokens[*i];
        *i += 1; // 0x4ebc3f inc rax + 0x4ebc42 mov [rdx],rax

        if is_unary_tag(t) {
            // 0x4ebcba call 0x4ebbe0
            let sub = Self::simplify_recursive(tokens, i);
            if let [CONST(value)] = sub.as_slice() {
                // 0x4ebcd4 cmp dword [r14],0x11 ⇒ 跳表 0x1c3cb4 ⇒ 0x4ebfab 写回 CONST
                out.push(CONST(Self::evaluate_token(&t, *value, 0.0)));
                return out;
            }
            // 0x4ebd08..：push(op) 后 extend(子式)（子式**保留**）
            out.push(t);
            out.extend_from_slice(&sub);
            return out;
        }

        if is_leaf_tag(t) {
            // 0x4ebc5f..0x4ebc96：叶子原样返回（len = 1）
            out.push(t);
            return out;
        }

        // 二元（ADD/SUB/MUL/DIV/POW）：0x4ebd87 左、0x4ebda2 右
        let left = Self::simplify_recursive(tokens, i);
        let right = Self::simplify_recursive(tokens, i);
        if let ([CONST(a)], [CONST(b)]) = (left.as_slice(), right.as_slice()) {
            // 0x4ebde3 call 0x4eb920
            out.push(CONST(Self::evaluate_token(&t, *a, *b)));
            return out;
        }
        // 0x4ebe2d..0x4ebef0：push(op) + extend(左) + extend(右)
        out.push(t);
        out.extend_from_slice(&left);
        out.extend_from_slice(&right);
        out
    }
}

#[cfg(test)]
mod parser_tests {
    use super::*;

    #[derive(serde::Deserialize)]
    #[serde(untagged)]
    enum Truth {
        Pattern { pattern: String },
        Fragment { fragment: String, token: String },
        Expression {
            text: String,
            matched: Vec<String>,
            raw: String,
            infix: String,
            prefix: String,
        },
        Cursor { tags: Vec<usize>, start: usize, end: usize, result: String },
    }

    fn encode(tokens: &[Token]) -> String {
        tokens.iter().map(|t| match t.tag() {
            Const => format!("17:{:016x}", t.value().to_bits()),
            tag => (tag as u64).to_string(),
        }).collect::<Vec<_>>().join(" ")
    }

    /// 同时校验片段、改写与选根，避免错误在最后一步相互抵消。
    #[test]
    fn native_parser_stages_and_eval_positions() {
        use std::panic::{catch_unwind, AssertUnwindSafe};
        let mut pairs = std::collections::HashSet::new();
        let cases = include_str!("../re/fixtures/math_function_truth.jsonl");
        for line in cases.lines() {
            match serde_json::from_str::<Truth>(line).unwrap() {
                Truth::Pattern { pattern } => assert_eq!(TOKEN_PATTERN, pattern),
                Truth::Fragment { fragment, token } => {
                    let got = FunctionToken::new(&fragment)
                        .map(|v| encode(&[v]))
                        .unwrap_or_else(|| "20".to_owned());
                    assert_eq!(got, token, "{fragment:?}");
                }
                Truth::Expression { text, matched, raw, infix: expected, prefix } => {
                    let normalized = normalize(text.clone());
                    let regex = Regex::new(TOKEN_PATTERN).unwrap();
                    let parts: Vec<_> = regex.find_iter(&normalized).map(|m| m.as_str()).collect();
                    assert_eq!(parts, matched, "{text:?}");
                    let tokens = lex(&text);
                    assert_eq!(encode(&tokens), raw, "{text:?}");
                    pairs.extend(tokens.windows(2).map(|w| (w[0].tag() as u64, w[1].tag() as u64)));
                    let regular = MathFunction::create_regular_notation_tokens(text.clone());
                    assert_eq!(encode(&regular), expected, "{text:?}");
                    let converted = PolishNotationConverter::to_polish_notation(regular);
                    assert_eq!(encode(&converted), prefix, "{text:?}");
                    let function = MathFunction::new(text.clone());
                    assert_eq!(encode(function.tokens()), prefix, "{text:?}");
                    assert_eq!(parse(&text), function.tokens(), "{text:?}");
                }
                Truth::Cursor { tags, start, end, result } => {
                    let table = [
                        VarX, VarY, VarDy, Add, Sub, UnaryMinus, Mul, Divide, Pow, Sqrt,
                        Log, Ln, Exp, Abs, Sin, Cos, Tan, Const, LeftBracket, RightBracket,
                    ];
                    let tokens: Vec<_> = tags.iter().map(|&t| match table[t] {
                        Const => Token::constant(2.0),
                        tag => Token::op(tag),
                    }).collect();
                    let mut pos = start;
                    let value = catch_unwind(AssertUnwindSafe(|| {
                        MathFunction::evaluate_recursive(&tokens, &mut pos, 3.0, -2.0, 0.5)
                    }));
                    let output = match value {
                        Ok(y) => format!("{:016x}", y.to_bits()),
                        Err(payload) => {
                            let expected = format!("Invalid token {:?}", tokens[pos - 1]);
                            assert_eq!(payload.downcast_ref::<String>(), Some(&expected));
                            "panic".to_owned()
                        }
                    };
                    assert_eq!((pos, output), (end, result), "{line}");
                }
            }
        }
        // 单词构造不产生 tag 5。余下 19 种原始 tag 的全部有序对都有真值。
        assert_eq!(pairs.len(), 19 * 19);
        assert!(pairs.iter().all(|&(a, b)| a != 5 && b != 5));
        assert_eq!(std::mem::size_of::<FunctionToken>(), 16);
        assert_eq!(std::mem::size_of::<MathFunction>(), 24);
        assert_eq!(std::mem::size_of::<PolishNotationConverter>(), 48);
    }

    fn tags(text: &str) -> Vec<u32> {
        parse(text).iter().map(|t| t.tag() as u32).collect()
    }

    /// 括号**平衡**的文本：解析结果与"遇到 `)` 就收工"的老实现完全一样。
    #[test]
    fn balanced_texts_are_unaffected() {
        assert_eq!(tags("x"), vec![0]);
        assert_eq!(tags("(x+1)(x-1)"), vec![6, 3, 0, 17, 4, 0, 17]);
        assert_eq!(tags("sin(x)"), vec![14, 0]);
        assert_eq!(tags("(((x)))"), vec![0]);
        assert_eq!(tags("2+(x))"), vec![3, 17, 0]);
    }

    /// 无主的 `)` 会降低右侧深度，后续词元照常参与选根（真解析器 `0x4ed670` 的实测值，
    /// `docs/06-verification.md` (6-24)；13 条全集见 `tests/parse_stray_paren.rs`）。
    #[test]
    fn unmatched_close_reduces_depth() {
        assert_eq!(tags("x)"), vec![0]);
        assert_eq!(tags("x)+1"), vec![3, 0, 17]);
        assert_eq!(tags("(x)+1)"), vec![3, 0, 17]);
        assert_eq!(tags("x)+2"), vec![3, 0, 17]);
        assert_eq!(tags("sin(x))"), vec![14, 0]);
        // 右括号之后仍可插入乘号（真解析器：`x)2 -> [MUL, VAR_X, CONST]`）
        assert_eq!(tags("x)2"), vec![6, 0, 17]);
        assert_eq!(tags("sin(x))2"), vec![6, 14, 0, 17]);
        assert_eq!(tags("x)*2"), vec![6, 0, 17]);
        assert_eq!(tags("x)+"), vec![3, 0, 17]);
        assert_eq!(tags("x))"), vec![0]);
        // 负深度处的 `^` 作用在**整条式子**上（是整条子表达式结束，不是最近一个乘子结束）
        assert_eq!(tags("x)^2"), vec![8, 0, 17]);
        assert_eq!(tags("x+2)3"), vec![6, 3, 0, 17, 17]);
        assert_eq!(tags(")"), Vec::<u32>::new());
        assert_eq!(tags("()"), Vec::<u32>::new());
        assert_eq!(tags("(x"), vec![0]);
    }

    /// 真语料里的那一例（`1782675382#0`）：老实现只解析出第一项（12 个 token），
    /// 真解析器给 27 个 token 的 `SUB(ADD(…), CONST)`。
    #[test]
    fn unbalanced_real_corpus_text_keeps_the_tail() {
        let text = "14/(1+exp(100*(x-19)^2)))+24/(1+exp(100*(x-24)^2)) - 4.323";
        let toks = parse(text);
        assert_eq!(toks.len(), 27, "括号不平衡时不该截断");
        assert_eq!(toks[0].tag(), Sub, "根是 SUB");
        assert_eq!(toks[1].tag(), Add, "左子是 ADD");
        assert_eq!(toks.last().unwrap().tag(), Const);
        assert_eq!(toks.last().unwrap().value(), 4.323);
    }

    /// **函数链后面紧跟 `-`：整条链被丢掉，`-` 当一元负号**（`docs/03` §3）。
    ///
    /// 每条都是真二进制 `0x4ed670` 的直调观测（`tools/parse_matrix.py`，同一批也钉在
    /// `fixtures/parse_matrix_truth.tsv`）。旧实现把函数当成"缺操作数的节点"留着，
    /// 于是 `sin-x` 给 `SUB(SIN, X)` —— 那是错的。
    #[test]
    fn func_chain_before_minus_is_dropped() {
        assert_eq!(tags("sin-x"), vec![5, 0]); // NEG, VAR_X
        assert_eq!(tags("sin-x^2"), vec![5, 8, 0, 17]); // NEG, POW, X, 2（负号比 ^ 松）
        assert_eq!(tags("logtan-.5"), vec![5, 17]); // 链上 log/tan 一起丢
        assert_eq!(tags("2sin-3"), vec![6, 17, 5, 17]); // MUL, 2, NEG, 3
        assert_eq!(tags("sin-sin"), vec![5, 14]); // 右边的 sin 没操作数、照样留
        assert_eq!(tags("-sin-x"), vec![5, 5, 0]);
        // 两个幂同级。右侧幂当根，左段中的负号只消费 x。
        assert_eq!(tags("2^sin-x^2"), vec![8, 8, 17, 5, 0, 17]);
        // `+` `*` `^` 不触发丢弃
        assert_eq!(tags("sin+2"), vec![3, 14, 17]);
        assert_eq!(tags("sin*-x"), vec![6, 14, 5, 0]);
        assert_eq!(tags("sin^2(x)"), vec![6, 8, 14, 17, 0]);
        assert_eq!(tags("sin"), vec![14]);
        assert_eq!(tags("sin+"), vec![3, 14, 17]);
    }

    /// **`+` / `-` 缺左操作数都补 `CONST 0`**；一元负号**只**在操作数位置产生。
    ///
    /// 旧实现在 `expr()` 里把"左缺的 `-`"翻成一元负号，于是 `)-1e3` 给 `NEG(...)`；
    /// 真二进制是 `SUB(CONST 0, ...)`（真值同 `fixtures/parse_matrix_truth.tsv`）。
    #[test]
    fn missing_left_operand_of_minus_is_zero() {
        assert_eq!(tags(")-1e3"), vec![4, 17, 6, 6, 17, 17, 17]);
        assert_eq!(tags(")-x"), vec![4, 17, 0]);
        assert_eq!(tags("x)+"), vec![3, 0, 17]); // `+` 那条不变
    }

    /// **小写化只折叠 ASCII 大写**（真解析器 `0x4ed7a3`–`0x4ed7ba`），
    /// 不是 Rust 的 `str::to_lowercase()`（全 Unicode）。
    ///
    /// 唯一可观测差别是 `Π`（U+03A0）：Unicode 折叠会把它变成 `π` → `n` → CONST π；
    /// 真解析器不动它 ⇒ 未匹配字符、被跳过。`π` 本身两条路一样（都是 CONST π）。
    #[test]
    fn lowercasing_is_ascii_only() {
        assert_eq!(tags("\u{03a0}"), Vec::<u32>::new()); // 空 token 串
        assert_eq!(tags("\u{03a0}x"), vec![0]);
        assert_eq!(tags("\u{03c0}\u{03a0}"), vec![17]);
        assert_eq!(tags("\u{03c0}"), vec![17]);
        assert_eq!(tags("PI"), vec![17]); // ASCII 折照旧
        assert_eq!(tags("SIN(X)"), vec![14, 0]);
    }
}

#[cfg(test)]
#[derive(Default)]
struct Draws {
    words: std::vec::IntoIter<u32>,
    indices: std::vec::IntoIter<usize>,
    samples: std::vec::IntoIter<f64>,
    requested: Vec<(f64, f64)>,
}

#[cfg(test)]
impl Draws {
    fn new(words: &[u32], indices: &[usize], samples: &[f64]) -> Self {
        Self {
            words: words.to_vec().into_iter(),
            indices: indices.to_vec().into_iter(),
            samples: samples.to_vec().into_iter(),
            requested: Vec::new(),
        }
    }
}

#[cfg(test)]
impl FunctionRng for Draws {
    fn word(&mut self) -> u32 { self.words.next().expect("unexpected u32") }
    fn index(&mut self) -> usize { self.indices.next().expect("unexpected index") }
    fn normal(&mut self, mean: f64, sigma: f64) -> f64 {
        self.requested.push((mean, sigma));
        self.samples.next().expect("unexpected normal draw")
    }
}

#[cfg(test)]
mod denom_randomizer_tests {
    //! T108：`FunctionRandomizer::adjust_tokens`（linux `0x4ee0e0` / arm64 `0x447390`）。
    //!
    //! 期望值来源 = **反汇编读出的常量/分支**，不是"我方输出"：
    //!  * 权重表 `.rodata 0x1c47d0`（20 × int32）⇒ `1 + Σ arity` 决定补几个
    //!  * `rand % 50` 的两个阈值：`0x4ee254 cmp 0x19`（25）、`0x4ee2c0 cmp 0x2a`（42）
    //!  * 常量系数 `.rodata 0x19f758` = `10.2`；常量 token 的 tag = `0x11`（17 = `Const`）
    //!  * 非终态 tag：`cmovb` 那一臂给 0（`VarX`），否则给 `flag`（0/1 = `VarX`/`VarY`）
    //!
    //! 下面用注入分支样本检查边界。原版随机流另由工具对拍。
    use super::*;

    fn arity_sum(tokens: &[Token]) -> i32 {
        tokens.iter().map(|t| TOKEN_ARITY[t.tag() as usize]).sum()
    }

    #[test]
    fn arity_table_is_the_rodata_array() {
        // `.rodata 0x1c47d0` 80 字节 = 20 个 int32，本轮实读
        assert_eq!(TOKEN_ARITY.len(), 20);
        assert_eq!(&TOKEN_ARITY[..3], &[-1, -1, -1]); // VarX/VarY/VarDy
        assert_eq!(&TOKEN_ARITY[3..9], &[1, 1, 0, 1, 1, 1]); // Add..Pow（UnaryMinus=0）
        assert_eq!(&TOKEN_ARITY[17..], &[-1, -1, -1]); // Const / L / R 括号
        assert_eq!(ADJUST_CONST_RANGE.to_bits(), 0x4024_6666_6666_6666); // 10.2
        // 完整前缀表达式 Σ = -1 ⇒ 一个都不补
        for text in ["x", "x+1", "sin(x)", "(x*2)-1", "0.00"] {
            let toks = parse(text);
            assert_eq!(arity_sum(&toks), -1, "{text} 的 Σ 应是 -1");
        }
        // 缺操作数：单个二元算子 ⇒ Σ = +1 ⇒ 补 2 个
        assert_eq!(arity_sum(&[Token::op(Function::Add)]), 1);
    }

    #[test]
    fn adjust_tokens_fills_missing_operands_with_injected_rng() {
        let mut rng = Draws::new(&[24, 30], &[], &[25.5]);
        let out = FunctionRandomizer::default().adjust_tokens(vec![Token::op(Add)], &mut rng);
        assert_eq!(out, [Token::op(Add), Token::constant(25.5), Token::op(VarX)]);
        assert_eq!(rng.requested, [(0., 10.2)]);
    }

    #[test]
    fn adjust_tokens_third_branch_uses_the_flag() {
        for (diff_eq, tag) in [(false, VarX), (true, VarY)] {
            let mut rng = Draws::new(&[42, 49], &[], &[]);
            let out = FunctionRandomizer { diff_eq }.adjust_tokens(vec![Token::op(Add)], &mut rng);
            assert_eq!(out, [Token::op(Add), Token::op(tag), Token::op(tag)]);
        }
    }

    #[test]
    fn adjust_tokens_stops_at_the_first_complete_expression() {
        let mut tokens = parse("sin(x)+1");
        let randomizer = FunctionRandomizer { diff_eq: true };
        let mut rng = Draws::default();
        assert_eq!(randomizer.adjust_tokens(tokens.clone(), &mut rng), tokens);
        tokens.extend([Token::op(Add), Token::constant(2.)]);
        assert_eq!(randomizer.adjust_tokens(tokens, &mut rng), parse("sin(x)+1"));
    }
}

#[cfg(test)]
mod remove_offset_tests {
    use super::*;

    /// 快捷构造：`c(3.0)` = `CONST 3`。
    fn c(v: f64) -> Token {
        Token::constant(v)
    }

    /// 真值的**来源**：`docs/06-verification.md` (6-125.4b) 用 unicorn 直调 `0x4eb830` 得到的输入输出表
    /// （T79，逐位）；下面每条都逐行对应那张表，**不是**我跑我方实现抄回来的输出。
    fn run(tokens: Vec<Token>) -> Vec<Token> {
        let mut f = MathFunction::from_tokens(tokens);
        f.remove_offset();
        f.into_tokens()
    }

    fn tags(tokens: &[Token]) -> Vec<u64> {
        tokens.iter().map(|t| t.tag() as u64).collect()
    }

    /// 表 1–2：最外层 `± CONST` 被剥掉（`4eb868` 的 {3,4} 两支都走同一条路）。
    #[test]
    fn strips_outer_add_or_sub_const() {
        let x = Token::op(Function::VarX);
        assert_eq!(
            run(vec![Token::op(Function::Add), x, c(3.0)]),
            vec![x],
            "真函数：[ADD,VAR_X,C(3)] -> [VAR_X]"
        );
        assert_eq!(
            run(vec![Token::op(Function::Sub), x, c(3.0)]),
            vec![x],
            "真函数：[SUB,VAR_X,C(3)] -> [VAR_X]"
        );
    }

    /// 表 3：**连剥两层**（`4eb8e7 jne` 回跳那一轮）。
    #[test]
    fn strips_repeatedly() {
        let v = run(vec![
            Token::op(Function::Sub),
            Token::op(Function::Add),
            Token::op(Function::VarX),
            c(3.0),
            c(1.0),
        ]);
        assert_eq!(tags(&v), vec![0], "真函数：[SUB,ADD,VAR_X,C(3),C(1)] -> [VAR_X]");
    }

    /// 表 4：中间的表达式**整棵**保留（一元 `sin` 那个子树不动）。
    #[test]
    fn keeps_middle_expression_intact() {
        let v = run(vec![
            Token::op(Function::Add),
            Token::op(Function::Sin),
            Token::op(Function::VarX),
            c(3.0),
        ]);
        assert_eq!(
            tags(&v),
            vec![Function::Sin as u64, Function::VarX as u64],
            "真函数：[ADD,SIN,VAR_X,C(3)] -> [SIN,VAR_X]"
        );
    }

    /// 表 5：中间是**一个常量**也算"完整表达式"（`n == len-1` 成立）。
    #[test]
    fn keeps_middle_constant() {
        let v = run(vec![Token::op(Function::Add), c(8.0), c(3.0)]);
        assert_eq!(tags(&v), vec![Function::Const as u64]);
        assert_eq!(v[0].value(), 8.0, "留下的必须是**中间**那个 8，不是末位的 3");
    }

    /// 表 6–8：四条"剥不动"的路（首 token 不是 ±、或 n != len-1）。
    #[test]
    fn leaves_non_matching_sequences_alone() {
        let x = Token::op(Function::VarX);
        let y = Token::op(Function::VarY);
        for (input, why) in [
            (
                vec![Token::op(Function::Mul), x, c(3.0)],
                "[MUL,…]：4eb868 的 tag 只认 3/4",
            ),
            (vec![Token::op(Function::Add), x], "[ADD,VAR_X]：n(1) != len-1(1)? 相等但末 token 非 CONST"),
            (
                vec![Token::op(Function::Add), x, y, c(3.0)],
                "[ADD,VAR_X,VAR_Y,C]：n=2 != len-1=3",
            ),
            (
                vec![Token::op(Function::Add), x, c(3.0), c(4.0)],
                "[ADD,VAR_X,C(3),C(4)]：中间不是**一个**表达式（n=2 != 3）",
            ),
            (
                vec![Token::op(Function::Add), c(1.0), Token::op(Function::Add), x, c(2.0)],
                "[ADD,C(1),ADD,VAR_X,C(2)]：n=2 != len-1=4",
            ),
            (
                vec![Token::op(Function::Add), x, c(3.0), Token::op(Function::Add)],
                "[ADD,VAR_X,C(3),ADD]：4eb899 要求末 token 是 0x11=CONST",
            ),
        ] {
            let before = input.clone();
            assert_eq!(run(input), before, "{why}");
        }
    }

    /// 表 10 / 12：中间是**复合表达式**时的两层剥离。
    #[test]
    fn strips_two_layers_through_composite_middle() {
        let x = Token::op(Function::VarX);
        let v = run(vec![
            Token::op(Function::Add),
            Token::op(Function::Add),
            x,
            c(1.0),
            c(2.0),
        ]);
        assert_eq!(tags(&v), vec![0], "真函数：[ADD,ADD,VAR_X,C(1),C(2)] -> [VAR_X]");

        let add = Token::op(Function::Add);
        let sub = Token::op(Function::Sub);
        let v = run(vec![sub, sub, sub, x, c(1.0), c(2.0), c(3.0)]);
        assert_eq!(tags(&v), vec![0], "真函数：[SUB×3,VAR_X,C1,C2,C3] -> [VAR_X]");
        assert_eq!(add.tag(), Function::Add);
    }

    /// 空表：`4eb83f test rbx,rbx ; je` ⇒ 立刻返回。
    #[test]
    fn empty_is_noop() {
        assert!(run(Vec::new()).is_empty());
    }

    /// 端到端：`x+3` 剥成 `x`（`parse` 给的 token 流形状见 `parser_tests::balanced_texts_are_unaffected`）。
    #[test]
    fn parse_then_remove_offset() {
        let mut f = MathFunction::from_text("x+3");
        assert_eq!(tags(f.tokens()), vec![3, 0, 17]);
        f.remove_offset();
        assert_eq!(tags(f.tokens()), vec![0]);
        assert_eq!(f.eval(2.0, 0.0, 0.0), 2.0, "剥偏移不改变函数值（x+3 的偏移是 +3）");
    }
}


#[cfg(test)]
mod simplify_tests {
    use super::*;

    // Both tables share their inputs. H14 exercises argument reduction for sin(1e300).
    // Linux 0x4ebbe0 and Windows x64 RVA 0x2ce80 return different constant bits.
    #[cfg(all(target_os = "windows", target_arch = "x86_64"))]
    const TRUTH: &str = include_str!("../re/fixtures/windows_simplify_truth.tsv");
    #[cfg(not(all(target_os = "windows", target_arch = "x86_64")))]
    const TRUTH: &str = include_str!("../re/fixtures/simplify_truth.tsv");

    fn tag_of(v: u64) -> Function {
        use Function::*;
        match v {
            0 => VarX,
            1 => VarY,
            2 => VarDy,
            3 => Add,
            4 => Sub,
            5 => UnaryMinus,
            6 => Mul,
            7 => Divide,
            8 => Pow,
            9 => Sqrt,
            10 => Log,
            11 => Ln,
            12 => Exp,
            13 => Abs,
            14 => Sin,
            15 => Cos,
            16 => Tan,
            17 => Const,
            18 => LeftBracket,
            19 => RightBracket,
            other => panic!("未知 tag {other}"),
        }
    }

    /// `3:0x4008000000000000,17:0x…` → `Vec<Token>`
    fn parse_tokens(s: &str) -> Vec<Token> {
        if s.is_empty() {
            return Vec::new();
        }
        s.split(',')
            .map(|item| {
                let (t, b) = item.split_once(':').expect("token 编码 tag:bits");
                Token::from_parts(
                    tag_of(t.parse().unwrap()),
                    f64::from_bits(u64::from_str_radix(&b[2..], 16).unwrap()),
                )
            })
            .collect()
    }

    fn rows() -> Vec<Vec<&'static str>> {
        TRUTH
            .lines()
            .filter(|l| !l.starts_with('#') && !l.trim().is_empty())
            .map(|l| l.split('\t').collect())
            .collect()
    }

    /// **主判据**：104 条输入集，token 流 + 常量位型 + 消费计数逐位相同。
    #[test]
    fn simplify_recursive_matches_the_platform_fixture_bit_for_bit() {
        let mut n = 0usize;
        let mut folded = 0usize;
        for f in rows() {
            assert_eq!(f.len(), 9, "夹具列数不对: {f:?}");
            let id = f[0];
            let idx_in: usize = f[3].parse().unwrap();
            let toks = parse_tokens(f[4]);
            let want_idx: usize = f[5].parse().unwrap();
            let want = parse_tokens(f[6]);

            let mut i = idx_in;
            let got = MathFunction::simplify_recursive(&toks, &mut i);

            assert_eq!(i, want_idx, "{id}: 消费计数 i 与真二进制不同");
            assert_eq!(
                got.len(),
                want.len(),
                "{id}: token 数不同（我方 {got:?} / 二进制 {want:?}）"
            );
            for (k, (g, w)) in got.iter().zip(want.iter()).enumerate() {
                assert_eq!(g.tag(), w.tag(), "{id}: 第 {k} 个 token 的 tag 不同");
                assert_eq!(
                    g.value().to_bits(),
                    w.value().to_bits(),
                    "{id}: 第 {k} 个 token 的 value 位型不同（我方 {:?} / 二进制 0x{:016x}）",
                    g.value(),
                    w.value().to_bits()
                );
            }
            if got.len() == 1 && got[0].tag() == Const && want.len() == 1 {
                folded += 1;
            }
            n += 1;
        }
        assert_eq!(n, 104, "夹具行数（预注册 §2 的 A–K 家族合计 104 条）");
        assert!(folded >= 40, "真的发生了折叠的行数（实测 {folded}）");
    }

    /// **反面对照（判据非空）**：把 B03 的 `CONST(3)` 改 1 ulp，我方输出必须**不再**等于真值。
    ///
    /// 证明上面那条测试不是在"两边都读同一份夹具"里自证：它真的对输入敏感。
    #[test]
    fn the_truth_table_is_input_sensitive() {
        let mut i = 0;
        let got = MathFunction::simplify_recursive(
            &vec![Token::op(Mul), Token::constant(2.0), Token::constant(3.0)],
            &mut i,
        );
        assert_eq!(got.len(), 1);
        assert_eq!(got[0].value().to_bits(), 6.0f64.to_bits(), "真值 MUL(2,3) = 6.0");

        let one_ulp_up = f64::from_bits(3.0f64.to_bits() + 1);
        let mut i = 0;
        let got = MathFunction::simplify_recursive(
            &vec![
                Token::op(Mul),
                Token::constant(2.0),
                Token::constant(one_ulp_up),
            ],
            &mut i,
        );
        assert_eq!(got.len(), 1);
        assert_ne!(
            got[0].value().to_bits(),
            6.0f64.to_bits(),
            "输入改 1 ulp 后仍与真值相同 ⇒ 判据是空的"
        );
        assert_eq!(
            got[0].value().to_bits(),
            (2.0f64 * one_ulp_up).to_bits(),
            "扰动后必须等于 mulsd 的结果"
        );
    }

    /// 两个集合的**位掩码立即数**与机器码逐位相同（`0x4ebc45` / `0x4ebc50`）。
    #[test]
    fn operator_sets_are_the_two_immediates_from_the_machine_code() {
        let all = Function::ALL;
        let mut unary = 0u32;
        let mut leaf = 0u32;
        for t in all {
            if is_unary_tag(Token::op(t)) {
                unary |= 1 << (t as u32);
            }
            if is_leaf_tag(Token::op(t)) {
                leaf |= 1 << (t as u32);
            }
            assert!(
                !(is_unary_tag(Token::op(t)) && is_leaf_tag(Token::op(t))),
                "两个集合不许相交（机器码是两支互斥的 bt）"
            );
        }
        assert_eq!(unary, 0x1fe20, "`0x4ebc45 mov eax,0x1fe20`");
        assert_eq!(leaf, 0xe0007, "`0x4ebc50 mov eax,0xe0007`");
        // 剩下的必须是 5 个二元算子（没有第 20 种可能）
        let binary: Vec<Function> = all
            .iter()
            .copied()
            .filter(|t| !is_unary_tag(Token::op(*t)) && !is_leaf_tag(Token::op(*t)))
            .collect();
        assert_eq!(binary, vec![Add, Sub, Mul, Divide, Pow]);
    }

    /// `evaluate_token`（`0x4eb920`）的 18 个臂：只钉**能逐位钉住**的那几条，
    /// 其余（libm 臂）由主测试的 `.tsv` 覆盖。
    #[test]
    fn evaluate_token_arms_match_the_rodata_jump_table() {
        let bin = |t: Function, a: f64, b: f64| MathFunction::evaluate_token(&Token::op(t), a, b);
        assert_eq!(bin(Add, 2.0, 3.0), 5.0);
        assert_eq!(bin(Sub, 2.0, 3.0), -1.0);
        assert_eq!(bin(Mul, 2.0, 3.0), 6.0);
        assert_eq!(bin(Divide, 6.0, 3.0), 2.0);
        assert_eq!(bin(Pow, 2.0, 10.0), 1024.0);
        assert_eq!(bin(UnaryMinus, 3.0, 0.0), -3.0);
        assert_eq!(bin(Abs, -3.5, 0.0), 3.5);
        assert_eq!(bin(Sqrt, 4.0, 0.0), 2.0);
        // `Const` 臂读**该 token 自己的** value（`0x4eb96f movsd xmm0,[rdi+8]`）
        assert_eq!(MathFunction::evaluate_token(&Token::constant(7.5), 1.0, 2.0), 7.5);
        // `VAR_*` 臂返回 0.0（`0x4eb939 xorps xmm0,xmm0`）
        for t in [VarX, VarY, VarDy] {
            assert_eq!(bin(t, 1.0, 2.0), 0.0);
        }
        // `Div` 是裸 `divsd`：`0/0` 给**负 NaN**、`1/0` 给 `+inf`
        assert_eq!(bin(Divide, 0.0, 0.0).to_bits(), 0xfff8_0000_0000_0000);
        assert_eq!(bin(Divide, 1.0, 0.0), f64::INFINITY);
        // `Pow` 走 libm `pow`：`(-0.0)^-1 = -inf`（python `**` 会给 +inf ⇒ 预注册 §1.4）
        assert_eq!(bin(Pow, -0.0, -1.0), f64::NEG_INFINITY);
    }

    /// **生态结论（代码侧的一半）**：解析器不折、求值器不折，折叠只是**另一个函数**。
    ///
    /// 真二进制的调用图（`addr_probe.py callers 0x4ebbe0` = 7 条 `call rel32`，全在函数进化器
    /// `0x51b440` / `0x51d080` 与本函数自身里）⇒ 玩家输入的 `2*3+1` 在解析后**仍是 5 个 token**。
    /// 这条测试钉住的是：我方 `parse` 的产物**不是**折叠后的产物，
    /// 而 `eval` 直接吃解析产物、结果与折叠后求值相同（折叠不改数值）。
    #[test]
    fn parser_and_evaluator_do_not_fold_but_agree_in_value() {
        let toks = parse("2*3+1");
        assert_eq!(
            toks.iter().map(|t| t.tag() as u64).collect::<Vec<_>>(),
            vec![Add as u64, Mul as u64, Const as u64, Const as u64, Const as u64],
            "解析器不折叠（docs/06-verification.md (6-125.4a) 的值级读数：真解析器给 5 个 token）"
        );
        let mut i = 0;
        let folded = MathFunction::simplify_recursive(&toks, &mut i);
        assert_eq!(folded.len(), 1, "折叠才是把 5 个 token 压成 1 个");
        assert_eq!(folded[0].tag(), Const);
        assert_eq!(folded[0].value().to_bits(), 7.0f64.to_bits());
        // 折叠不改数值 ⇒ 两条路径的值必须逐位相同（这也是"它不该进玩家求值路径"的
        // 语义依据：接不接它，玩家看到的值都一样，接了只会把 AI 专用的中间结构写进
        // 玩家的函数文本）
        assert_eq!(
            eval(&toks, 0.0, 0.0, 0.0).to_bits(),
            eval(&folded, 0.0, 0.0, 0.0).to_bits()
        );
        assert_eq!(i, 5, "消费计数 = 5（1 个 + 挖掉 3 个 token 的子式 + 1）");
    }

    /// 三条"十进制反推会错"的活例子（`docs/06-verification.md` (6-156.3) 的教训）。
    #[test]
    fn decimal_arithmetic_would_get_these_wrong() {
        // exp(ln 7) 差 **1 ulp**：真值 6.999999999999999，不是 7.0
        let mut i = 0;
        let got = MathFunction::simplify_recursive(
            &vec![Token::op(Exp), Token::op(Ln), Token::constant(7.0)],
            &mut i,
        );
        assert_eq!(got.len(), 1);
        assert_eq!(got[0].value().to_bits(), 0x401b_ffff_ffff_ffff);
        assert_ne!(got[0].value().to_bits(), 7.0f64.to_bits());
        // (1+1)^(2*2) = 16，不是 2^2
        let mut i = 0;
        let got = MathFunction::simplify_recursive(
            &vec![
                Token::op(Pow),
                Token::op(Add),
                Token::constant(1.0),
                Token::constant(1.0),
                Token::op(Mul),
                Token::constant(2.0),
                Token::constant(2.0),
            ],
            &mut i,
        );
        assert_eq!(got.len(), 1);
        assert_eq!(got[0].value().to_bits(), 16.0f64.to_bits());
        // sqrt(-1) 是 `sqrtsd` 给的**负** NaN
        let mut i = 0;
        let got = MathFunction::simplify_recursive(
            &vec![Token::op(Sqrt), Token::constant(-1.0)],
            &mut i,
        );
        assert_eq!(got[0].value().to_bits(), 0xfff8_0000_0000_0000);
    }

    /// 部分折叠：外层不可折时，**子式已经被折过了**（`E07` 直证；`I04` 是空右操作数）。
    #[test]
    fn partial_fold_keeps_the_simplified_subtree() {
        let mut i = 0;
        let got = MathFunction::simplify_recursive(
            &vec![
                Token::op(Add),
                Token::op(VarX),
                Token::op(Mul),
                Token::constant(2.0),
                Token::constant(3.0),
            ],
            &mut i,
        );
        assert_eq!(i, 5);
        assert_eq!(got.iter().map(|t| t.tag()).collect::<Vec<_>>(), vec![Add, VarX, Const]);
        assert_eq!(got[2].value().to_bits(), 6.0f64.to_bits(), "右子式必须已折成 CONST(6)");

        // I04：`[ADD, [ADD,1,2]]` ⇒ 左子式折成 C(3)、右子式是空流 ⇒ 外层不折
        let mut i = 0;
        let got = MathFunction::simplify_recursive(
            &vec![
                Token::op(Add),
                Token::op(Add),
                Token::constant(1.0),
                Token::constant(2.0),
            ],
            &mut i,
        );
        assert_eq!(i, 4);
        assert_eq!(got.iter().map(|t| t.tag()).collect::<Vec<_>>(), vec![Add, Const]);
        assert_eq!(got[1].value().to_bits(), 3.0f64.to_bits());
    }
}

#[cfg(test)]
mod randomizer_region_tests {
    //! `create_random_region` / `mutate_fine_tune` / `mutate_function` 的控制流（随机源注入）。
    use super::*;

    #[test]
    fn region_length_comes_from_normal_10_5_and_truncates() {
        let mut rng = Draws::new(&[11, 11], &[], &[2.9]);
        let randomizer = FunctionRandomizer::default();
        let toks = randomizer.create_random_region(&mut rng);
        assert_eq!(rng.requested, [(10., 5.)]);
        assert_eq!(toks, [Token::op(Function::VarX); 2]);
        for len in [0.9, -3.] {
            assert!(randomizer.create_random_region(&mut Draws::new(&[], &[], &[len])).is_empty());
        }
    }

    #[test]
    fn region_buckets_cover_all_85_values() {
        use crate::graphwar_function_evolutionator::{table, VarMode};
        for (diff_eq, mode) in [(false, VarMode::Normal), (true, VarMode::DiffEq)] {
            let mut r = 0;
            for &(want, n) in table(mode) {
                for _ in 0..n {
                    let mut rng = Draws::new(&[r + 85], &[], &[1., 7.5]);
                    let toks = FunctionRandomizer { diff_eq }.create_random_region(&mut rng);
                    assert_eq!(toks.len(), 1);
                    assert_eq!(toks[0].tag(), want, "r={r}");
                    if want == Function::Const {
                        assert_eq!(toks[0].value(), 7.5);
                        assert_eq!(rng.requested[1], (0., 10.2));
                    }
                    r += 1;
                }
            }
            assert_eq!(r, 85);
        }
    }

    #[test]
    fn fine_tune_without_leaves_is_identity() {
        let ops = vec![Token::op(Add), Token::op(Sin)];
        let out = FunctionRandomizer::mutate_fine_tune(ops.clone(), &mut Draws::default());
        assert_eq!(out, ops);
    }

    #[test]
    fn fine_tune_const_scales_or_replaces() {
        for (word, sample, expected, sigma) in [(0, 0.5, 3., 1.), (1 << 31, -4.25, -4.25, 10.2)] {
            let mut rng = Draws::new(&[word], &[0], &[sample]);
            let out = FunctionRandomizer::mutate_fine_tune(vec![Token::constant(2.)], &mut rng);
            assert_eq!(out, [Token::constant(expected)]);
            assert_eq!(rng.requested, [(0., sigma)]);
        }
    }

    #[test]
    fn fine_tune_picks_the_kth_leaf() {
        let t = vec![Token::op(VarX), Token::op(Add), Token::constant(1.), Token::constant(5.)];
        let out = FunctionRandomizer::mutate_fine_tune(t, &mut Draws::new(&[0], &[5], &[1.]));
        assert_eq!(out[3], Token::constant(10.));
        assert_eq!(out[2], Token::constant(1.));
    }

    #[test]
    fn fine_tune_variable_inserts_op_then_const_before_it() {
        let sign = 1 << 31;
        for (op, words) in [(Add, vec![0]), (Divide, vec![sign, 0]), (Mul, vec![sign, sign])] {
            let out = FunctionRandomizer::mutate_fine_tune(
                vec![Token::op(VarX)], &mut Draws::new(&words, &[0], &[3.5]),
            );
            assert_eq!(out, [Token::op(op), Token::constant(3.5), Token::op(VarX)]);
        }
    }

    #[test]
    fn mutate_function_sign_bit_set_delegates_to_fine_tune() {
        let mut rng = Draws::new(&[1 << 31, 0], &[0], &[0.5]);
        let out = FunctionRandomizer::default().mutate_function(vec![Token::constant(2.)], &mut rng);
        assert_eq!(out, [Token::constant(3.)]);
    }

    #[test]
    fn mutate_function_splices_a_random_region_when_short() {
        // [+, 1, x] 在 [1,1) 插入 x 后只保留第一棵完整表达式。
        let parent = vec![Token::op(Add), Token::constant(1.), Token::op(VarX)];
        let mut rng = Draws::new(&[0, 11], &[1, 0], &[1.]);
        let out = FunctionRandomizer::default().mutate_function(parent, &mut rng);
        assert_eq!(out, [Token::op(Add), Token::op(VarX), Token::constant(1.)]);
        assert_eq!(rng.indices.len(), 0);
    }

    #[test]
    fn mutate_function_long_input_just_deletes_a_slice() {
        let mut parent = vec![Token::op(Sin); 19];
        parent.push(Token::op(VarX));
        let mut rng = Draws::new(&[0], &[2, 3], &[]);
        let out = FunctionRandomizer::default().mutate_function(parent, &mut rng);
        assert_eq!(out.len(), 17);
        assert_eq!(out.last(), Some(&Token::op(VarX)));
    }

    #[test]
    fn mutate_function_empty_input_becomes_the_region() {
        let mut rng = Draws::new(&[0, 21, 30, 30], &[], &[1.]);
        let out = FunctionRandomizer::default().mutate_function(Vec::new(), &mut rng);
        assert_eq!(out, [Token::op(Add), Token::op(VarX), Token::op(VarX)]);
    }
}

impl MathFunction {
    #[allow(clippy::inherent_to_string)]
    pub fn to_string(&self) -> String {
        self.to_string_recursive(&mut 0)
    }

    pub fn to_string_recursive(&self, pos: &mut usize) -> String {
        let start = *pos;
        let out = if let Some(&token) = self.tokens.get(start) {
            *pos += 1;
            match token {
                VAR_X => "x".to_owned(),
                VAR_Y => "y".to_owned(),
                VAR_DY => "y'".to_owned(),
                CONST(value) => const_text(value),
                UNARY_MINUS => "-".to_owned() + &self.to_string_recursive(pos),
                LEFT_BRACKET | RIGHT_BRACKET => panic!("Invalid token {token:?}"),
                _ => {
                    let (prefix, operator) = match token {
                        ADD => ("(", Some('+')),
                        SUBTRACT => ("(", Some('-')),
                        MULTIPLY => ("(", Some('*')),
                        DIVIDE => ("(", Some('/')),
                        POW => ("(", Some('^')),
                        SQRT => ("sqrt(", None),
                        LOG => ("log(", None),
                        LN => ("ln(", None),
                        EXP => ("exp(", None),
                        ABS => ("abs(", None),
                        SIN => ("sin(", None),
                        COS => ("cos(", None),
                        TAN => ("tan(", None),
                        _ => unreachable!(),
                    };
                    let mut out = prefix.to_owned();
                    let left = self.to_string_recursive(pos);
                    out.push_str(&left);
                    if let Some(op) = operator {
                        out.push(op);
                        let right = self.to_string_recursive(pos);
                        out.push_str(&right);
                    }
                    out.push(')');
                    out
                }
            }
        } else {
            String::new()
        };
        #[cfg(test)]
        crate::_scaffold::token::truth::returned(start, *pos, &out);
        out
    }
}

#[cfg(test)]
mod to_text_tests {
    use super::*;

    fn t(tag: Function) -> Token {
        Token::op(tag)
    }

    #[test]
    fn to_string_recursive_matches_the_real_function() {
        let cases: Vec<(Vec<Token>, &str, usize)> = vec![
            (vec![t(VarX)], "x", 1),
            (vec![t(Add), t(VarX), Token::constant(3.0)], "(x+3.00)", 3),
            (vec![t(Sin), t(VarX)], "sin(x)", 2),
            (vec![t(UnaryMinus), t(VarX)], "-x", 2),
            (vec![Token::constant(3.14159)], "3.14", 1),
            (vec![t(Mul), Token::constant(2.0), t(VarX)], "(2.00*x)", 3),
            (vec![t(Add), t(VarX)], "(x+)", 2),
            (
                vec![t(Add), t(VarX), Token::constant(3.0), Token::constant(4.0)],
                "(x+3.00)",
                3,
            ),
        ];
        for (tokens, want, want_pos) in cases {
            let f = MathFunction::from_tokens(tokens.clone());
            let mut pos = 0usize;
            let out = f.to_string_recursive(&mut pos);
            assert_eq!(out, want, "token stream {tokens:?}");
            assert_eq!(pos, want_pos, "cursor must advance past subexpression ({tokens:?})");
        }
    }

    #[test]
    fn to_string_recursive_starts_at_the_given_pos() {
        let f =
            MathFunction::from_tokens(vec![t(Sin), t(VarX), t(Add), t(VarY), Token::constant(1.0)]);
        let mut pos = 2usize;
        let out = f.to_string_recursive(&mut pos);
        assert_eq!(out, "(y+1.00)");
        assert_eq!(pos, 5);
    }

    #[test]
    fn leaves_and_functions() {
        assert_eq!(to_text(&[t(VarX)]), "x");
        assert_eq!(to_text(&[t(VarY)]), "y");
        assert_eq!(to_text(&[t(VarDy)]), "y'");
        assert_eq!(to_text(&[t(Sin), t(VarX)]), "sin(x)");
        assert_eq!(to_text(&[t(Tan), t(Sin), t(VarX)]), "tan(sin(x))");
        assert_eq!(to_text(&[t(Sqrt), t(Abs), t(VarX)]), "sqrt(abs(x))");
        let toks = [t(Sqrt), t(Add), t(VarX), Token::constant(1.0)];
        assert_eq!(to_text(&toks), "sqrt((x+1.00))");
    }

    #[test]
    fn binary_ops_are_always_parenthesised() {
        let toks = [
            t(Add),
            t(Mul),
            Token::constant(2.0),
            t(VarX),
            Token::constant(1.0),
        ];
        assert_eq!(to_text(&toks), "((2.00*x)+1.00)");
        let toks = [
            t(Pow),
            t(Pow),
            t(VarX),
            Token::constant(2.0),
            Token::constant(3.0),
        ];
        assert_eq!(to_text(&toks), "((x^2.00)^3.00)");
    }

    #[test]
    fn unary_minus_has_no_parentheses() {
        assert_eq!(to_text(&[t(UnaryMinus), t(VarX)]), "-x");
        assert_eq!(to_text(&[t(UnaryMinus), t(UnaryMinus), t(VarX)]), "--x");
        let toks = [t(Mul), t(UnaryMinus), Token::constant(1.06), t(VarX)];
        assert_eq!(to_text(&toks), "(-1.06*x)");
    }

    #[test]
    fn constants_use_two_decimals() {
        assert_eq!(const_text(0.0), "0.00");
        assert_eq!(const_text(-0.0), "-0.00");
        assert_eq!(const_text(1.0), "1.00");
        assert_eq!(const_text(0.5), "0.50");
        assert_eq!(const_text(12.3456), "12.35");
        assert_eq!(const_text(f64::NAN), "NaN");
        assert_eq!(const_text(f64::INFINITY), "inf");
        assert_eq!(const_text(f64::NEG_INFINITY), "-inf");
        assert_eq!(const_text(crate::PI), "3.14");
        assert_eq!(const_text(crate::E), "2.72");
    }

    #[test]
    fn missing_operands_become_empty_text() {
        assert_eq!(to_text(&[]), "");
        assert_eq!(to_text(&[t(Sin)]), "sin()");
        assert_eq!(to_text(&[t(Add), t(VarX)]), "(x+)");
        assert_eq!(to_text(&[t(UnaryMinus)]), "-");
    }

    #[test]
    fn brackets_are_reported_not_panicked() {
        let toks = [t(VarX), t(LeftBracket), t(RightBracket)];
        assert_eq!(to_text(&toks), "x");
        assert_eq!(try_to_text(&toks).as_deref(), Some("x"));
        assert_eq!(try_to_text(&[t(LeftBracket)]), None);
        assert_eq!(to_text(&[t(LeftBracket)]), "");
    }

    #[test]
    fn extra_tokens_are_left_unconsumed() {
        assert_eq!(to_text(&[t(VarX), t(VarY)]), "x");
    }
}
