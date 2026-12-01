//! 函数语言：文本 -> 前缀 token -> f64。
//!
//! 对应二进制：`src/graphwar_function_input.rs` 解析 `@0x4ed670`、
//! 求值 `@0x4eb9d0`。
//!
//! 行为规范见 `docs/03-function-language.md`。所有怪癖都是游戏行为，不是实现缺陷：
//! `^` 左结合、一元负号比 `^` 松、`log` 是 log10、隐式乘法、函数可省括号、
//! 缺失操作数不报错。
//!
//! 移植自上游已验证的 `graphwar_curve.py`（`lex` / `_Parser` / `Evaluator`）。
//! 注意 `_flatten` 遇到缺失子节点时**不补任何 token**——求值时后面的 token 会被
//! 当成缺的那个操作数读走，这正是游戏"缺操作数也照样出图"的来源。

use crate::{Token, E, PI};
use crate::Function::{self, *};

mod to_text;
pub use to_text::{const_text, is_printable, to_text, try_to_text, InvalidToken, CONST_DECIMALS};

// ---------------------------------------------------------------------------
// 1. 词法
// ---------------------------------------------------------------------------

fn is_digit(c: u8) -> bool {
    c.is_ascii_digit()
}

/// 在 `s[i..]` 处尝试匹配 `[0-9]*\.?[0-9]+`，返回 (结束位置, 值)。
///
/// 与原实现的正则在**贪婪 + 回溯**上等价：先尽量多吃数字，
/// 若后面没有小数点或小数位不足，就回退到更短的整体匹配。
fn match_number(s: &[u8], i: usize) -> Option<(usize, f64)> {
    let n = s.len();
    let mut j = i;
    while j < n && is_digit(s[j]) {
        j += 1;
    }
    // 贪婪版：[0-9]* .? [0-9]+
    if j < n && s[j] == b'.' {
        let mut k = j + 1;
        while k < n && is_digit(s[k]) {
            k += 1;
        }
        if k > j + 1 {
            let text = std::str::from_utf8(&s[i..k]).ok()?;
            return text.parse::<f64>().ok().map(|v| (k, v));
        }
    }
    if j > i {
        let text = std::str::from_utf8(&s[i..j]).ok()?;
        return text.parse::<f64>().ok().map(|v| (j, v));
    }
    // ".5" 形式
    if i < n && s[i] == b'.' {
        let mut k = i + 1;
        while k < n && is_digit(s[k]) {
            k += 1;
        }
        if k > i + 1 {
            let text = std::str::from_utf8(&s[i..k]).ok()?;
            return text.parse::<f64>().ok().map(|v| (k, v));
        }
    }
    None
}

/// 切词。原程序的顺序：整串**只把 ASCII 大写**转小写 -> `pi`/`π` 换成 `n` -> 正则切词（未匹配字符被跳过）。
///
/// ⚠️ 2026-11-08 更正（`dispatch/52` 差分矩阵，**逐位**）：小写化是**逐字节的 ASCII 折叠**，
/// 不是 Rust 的 `str::to_lowercase()`（后者是**全 Unicode** 的）。二进制入口那三条指令
/// （`0x4ed7a3`–`0x4ed7ba`：`c - 'A' < 0x1a ? c + 0x20 : c`）只会动 `A..=Z`。
///
/// 差别只在一个可观测点上：`Π`（U+03A0）。Unicode 折叠会把它变成 `π`，再被
/// `replace("π","n")` 变成 `n`（= CONST π）；真解析器**不动**它，于是它是个未匹配字符、
/// 被跳过 ⇒ 空 token 串。矩阵实测：`Π -> []`、`Πx -> [VAR_X]`、`πΠ -> [CONST π]`。
pub fn lex(text: &str) -> Vec<Token> {
    let mut lowered = String::with_capacity(text.len());
    for c in text.chars() {
        lowered.push(if c.is_ascii_uppercase() { c.to_ascii_lowercase() } else { c });
    }
    let lowered = lowered.replace("pi", "n").replace('\u{03c0}', "n");
    let s = lowered.as_bytes();
    let mut out = Vec::new();
    let mut i = 0usize;
    while i < s.len() {
        if let Some((end, v)) = match_number(s, i) {
            out.push(Token::constant(v));
            i = end;
            continue;
        }
        let rest = &s[i..];
        // 单字符与两字符记号，注意 "y'" 必须排在 "y" 之前
        let single: Option<Function> = match s[i] {
            b'(' => Some(LeftBracket),
            b')' => Some(RightBracket),
            b'x' => Some(VarX),
            b'+' => Some(Add),
            b'-' => Some(Sub),
            b'*' => Some(Mul),
            b'/' => Some(Divide),
            b'^' => Some(Pow),
            _ => None,
        };
        if let Some(f) = single {
            out.push(Token::op(f));
            i += 1;
            continue;
        }
        if rest.starts_with(b"y'") {
            out.push(Token::op(VarDy));
            i += 2;
            continue;
        }
        if rest.starts_with(b"y") {
            out.push(Token::op(VarY));
            i += 1;
            continue;
        }
        // 关键字：顺序与正则一致（长名在前）
        const KEYWORDS: &[(&[u8], Function)] = &[
            (b"sqrt", Sqrt),
            (b"log", Log),
            (b"abs", Abs),
            (b"sin", Sin),
            (b"cos", Cos),
            (b"tan", Tan),
            (b"ln", Ln),
            (b"n", Const),
            (b"exp", Exp),
            (b"e", Const),
        ];
        let mut matched = false;
        for (kw, f) in KEYWORDS.iter().copied() {
            if rest.starts_with(kw) {
                // n 是 π，e 是自然常数
                let v = if kw == b"n".as_slice() { PI } else { E };
                out.push(if f == Const { Token::constant(v) } else { Token::op(f) });
                i += kw.len();
                matched = true;
                break;
            }
        }
        if matched {
            continue;
        }
        // 未匹配字符被跳过（与 finditer 一致）
        i += 1;
    }
    out
}

// ---------------------------------------------------------------------------
// 2. 语法：递归下降 -> 树 -> 前缀序列
// ---------------------------------------------------------------------------

struct Node {
    op: Function,
    value: f64,
    kids: Vec<Option<Box<Node>>>,
}

impl Node {
    fn leaf(t: Token) -> Box<Node> {
        Box::new(Node { op: t.tag, value: t.value, kids: Vec::new() })
    }
    fn un(op: Function, a: Option<Box<Node>>) -> Option<Box<Node>> {
        Some(Box::new(Node { op, value: 0.0, kids: vec![a] }))
    }
    fn bin(op: Function, a: Option<Box<Node>>, b: Option<Box<Node>>) -> Option<Box<Node>> {
        Some(Box::new(Node { op, value: 0.0, kids: vec![a, b] }))
    }
    fn zero() -> Option<Box<Node>> {
        Some(Box::new(Node { op: Const, value: 0.0, kids: Vec::new() }))
    }
}

fn tag(t: &Token) -> Function {
    t.tag
}

fn starts_operand(t: &Token) -> bool {
    matches!(tag(t), VarX | VarY | VarDy | Const | LeftBracket | Sqrt | Log | Abs | Sin | Cos | Tan | Ln | Exp)
}

/// 只吃一个 primary 的一元函数（`(`/`)`、变量、常量不算）。
fn is_unary_fn(f: Function) -> bool {
    matches!(f, Sqrt | Log | Abs | Sin | Cos | Tan | Ln | Exp)
}

struct Parser {
    t: Vec<Token>,
    i: usize,
    /// 当前所处的括号层数（`(` 进、`)` 出）。
    depth: usize,
}

impl Parser {
    fn peek(&self) -> Option<&Token> {
        self.t.get(self.i)
    }
    fn take(&mut self) -> Option<Token> {
        let v = self.t.get(self.i).copied();
        if v.is_some() {
            self.i += 1;
        }
        v
    }

    /// 丢掉**没有配对的** `)`（深度 0 时），然后**继续解析**。
    ///
    /// 真解析器（`0x4ed670`）就是这么干的 —— unicorn 直调实测
    /// （`docs/06-verification.md` (6-24)；规则现状见 `docs/03` §10；
    /// 13 条观测钉在 `tests/parse_stray_paren.rs`）：
    ///
    /// ```text
    /// x)      -> [x]                  （多余 `)` 被吃掉）
    /// x)+1    -> [ADD, VAR_X, CONST]  （**不是**截断，继续解析）
    /// 2+(x))  -> [ADD, CONST, VAR_X]
    /// (x)+1)  -> [ADD, VAR_X, CONST]
    /// ```
    ///
    /// ⚠️ **只在 `expr()` 的循环里调用**，`term()` 里不许调 —— 无主 `)` 结束的是
    /// **整条子表达式**，不是最近的一个乘子。在 `term()` 里跳过会让后面的 `^`
    /// 整个丢失、让隐式乘法只乘到最右边的操作数上（`x+2)3` 会被解析成
    /// `ADD(x, MUL(2,3))`，而真二进制给 `MUL(ADD(x,2),3)`）。见 [`Parser::expr`]。
    ///
    /// 旧实现（更早的一版）遇到无主 `)` 就收工，于是
    /// `14/(1+exp(100*(x-19)^2)))+24/…` 只剩第一项（1290 发里 8 发真语料是这种
    /// "多一个右括号"的文本）。**对括号平衡的文本这是恒等操作**（一次都不触发）。
    fn skip_stray_close(&mut self) {
        while self.depth == 0 && matches!(self.peek().map(tag), Some(RightBracket)) {
            self.take();
        }
    }

    /// 加减层。**这一层同时是"无主 `)` 之后的重启点"**。
    ///
    /// 括号配对时它只处理 `+`/`-`（`term()` 会把 `*` `/` `^` 和隐式乘法都吃掉）。
    /// 一旦 [`Parser::skip_stray_close`] 丢掉了深度 0 上的 `)`，跳过的就是**整条
    /// 子表达式**的右边界，所以后面的一切都以 `left`（左侧整体）为左操作数重新开始：
    ///
    /// ```text
    /// x)^2      -> [POW, VAR_X, CONST 2]              （`^` 作用在整条式子上）
    /// x+2)3     -> [MUL, ADD, VAR_X, CONST 2, CONST 3]（隐式乘法乘在 `x+2` 上）
    /// x+)2*3    -> [MUL, MUL, ADD, VAR_X, 0, 2, 3]
    /// x)+1)^2   -> [POW, ADD, VAR_X, 1, 2]
    /// x)/2/3    -> [DIVIDE, DIVIDE, VAR_X, 2, 3]
    /// ```
    ///
    /// `*` `/`、`^`、隐式乘法这三支**只有刚跳过 `)` 才可能走到**：正常扫描时
    /// `term()` 不会在这些 token 上停下（`^` 也已由 `power()` 吃掉）。
    fn expr(&mut self) -> Option<Box<Node>> {
        let mut left = self.term();
        loop {
            self.skip_stray_close();
            let t = match self.peek() {
                Some(t) => *t,
                None => break,
            };
            match tag(&t) {
                Add | Sub => {
                    let op = tag(&t);
                    self.take();
                    let right = self.term();
                    // `+` / `-` 两侧缺都补 CONST 0（**包括左缺**）。
                    // 2026-11-08 更正（`dispatch/52` 差分矩阵，**逐位**）：左操作数缺失时
                    // 真解析器**不**把 `-` 变成一元负号，而是补 0 做二元减法：
                    // `)-1e3 -> SUB(CONST 0, MUL(MUL(1,e),3))`（我们旧版给 `NEG(...)`）。
                    // 一元负号只来自 `-` 出现在**操作数位置**时（[`Parser::unary`] /
                    // [`Parser::prefixed`]，含它们各自截走的"函数链 + `-`"那一支）。
                    let l = left.take().unwrap_or_else(|| Node::zero().unwrap());
                    let r = right.unwrap_or_else(|| Node::zero().unwrap());
                    left = Node::bin(op, Some(l), Some(r));
                }
                Mul | Divide => {
                    let op = tag(&t);
                    self.take();
                    left = Node::bin(op, left, self.unary());
                }
                Pow => {
                    self.take();
                    left = Node::bin(Pow, left, self.prefixed());
                }
                _ if starts_operand(&t) => {
                    // 隐式乘法：乘在**整条式子**上
                    left = Node::bin(Mul, left, self.unary());
                }
                _ => break,
            }
        }
        left
    }

    /// 乘除层。**这里不处理无主 `)`** —— 它属于上一层（见 [`Parser::expr`]）。
    fn term(&mut self) -> Option<Box<Node>> {
        let mut left = self.unary();
        loop {
            let t = match self.peek() {
                Some(t) => *t,
                None => break,
            };
            if matches!(tag(&t), Mul | Divide) {
                let op = tag(&t);
                self.take();
                left = Node::bin(op, left, self.unary());
            } else if starts_operand(&t) {
                // 隐式乘法
                left = Node::bin(Mul, left, self.unary());
            } else {
                break;
            }
        }
        left
    }

    /// 若当前位置是"**函数链 + `-`**"，则把两者都吃掉并返回 `true`；否则**一个 token 都不动**。
    ///
    /// 这是真解析器那条怪规则的落地（2026-11-08 差分矩阵，**逐位**，`docs/03` §14）：
    /// 函数名后面紧跟 `-` 时，**整条函数链被丢掉**，那个 `-` 当一元负号用。
    /// 它只在"操作数起点"上触发 —— [`Parser::unary`]（`-` 的负号层）与
    /// [`Parser::prefixed`]（`^` 的右操作数）各查一次，因为**两层吃操作数的深度不同**：
    ///
    /// ```text
    /// sin-x^2       -> NEG(POW(x,2))          走 unary：负号比 `^` 松
    /// 2^sin-x^2     -> POW(POW(2,NEG(x)),2)   走 prefixed：负号只吃 primary，`^2` 留在外层
    /// ```
    fn take_func_chain_before_minus(&mut self) -> bool {
        let save = self.i;
        let mut n = 0usize;
        while let Some(f) = self.peek().map(tag) {
            if !is_unary_fn(f) {
                break;
            }
            self.take();
            n += 1;
        }
        if n > 0 && matches!(self.peek().map(tag), Some(Sub | UnaryMinus)) {
            self.take();
            return true;
        }
        self.i = save;
        false
    }

    fn unary(&mut self) -> Option<Box<Node>> {
        if let Some(t) = self.peek() {
            if matches!(tag(t), Sub | UnaryMinus) {
                self.take();
                return Node::un(UnaryMinus, self.unary());
            }
        }
        if self.take_func_chain_before_minus() {
            return Node::un(UnaryMinus, self.unary());
        }
        self.power()
    }

    /// 幂：**左结合**（`2^3^2 = 64`）。
    fn power(&mut self) -> Option<Box<Node>> {
        let mut left = self.primary();
        loop {
            match self.peek() {
                Some(t) if tag(t) == Pow => {}
                _ => break,
            }
            self.take();
            left = Node::bin(Pow, left, self.prefixed());
        }
        left
    }

    fn prefixed(&mut self) -> Option<Box<Node>> {
        if let Some(t) = self.peek() {
            if matches!(tag(t), Sub | UnaryMinus) {
                self.take();
                return Node::un(UnaryMinus, self.prefixed());
            }
        }
        if self.take_func_chain_before_minus() {
            return Node::un(UnaryMinus, self.prefixed());
        }
        self.primary()
    }

    /// 原子：变量 / 常量 / 括号组。**函数不在这里**（[`Parser::primary`] 先收函数链）。
    fn atom(&mut self) -> Option<Box<Node>> {
        let t = match self.peek() {
            Some(t) => *t,
            None => return None,
        };
        match tag(&t) {
            VarX | VarY | VarDy | Const => {
                self.take();
                Some(Node::leaf(t))
            }
            LeftBracket => {
                self.take();
                self.depth += 1;
                let node = self.expr();
                self.depth -= 1;
                if let Some(p) = self.peek() {
                    if tag(p) == RightBracket {
                        self.take();
                    }
                }
                node
            }
            _ => None,
        }
    }

    fn primary(&mut self) -> Option<Box<Node>> {
        // —— 函数链：真解析器先把**连续的**函数名全部吃掉，再拿一个原子包起来 ——
        //
        // "链尾紧跟 `-`" 那一支**不在这里**：它由操作数的两个入口
        // （[`Parser::unary`] / [`Parser::prefixed`]）用
        // [`Parser::take_func_chain_before_minus`] 提前截走，因为两层的深度不同。
        //
        // 其余怪癖（`docs/03` §14，真二进制逐位）：
        //
        // ```text
        // sin+2 / sin*2  -> [ADD, SIN, CONST 2] / [MUL, SIN, CONST 2]（`+` `*` 不触发丢弃）
        // sin^2          -> [POW, SIN, CONST 2]                        （`sin` 没有操作数、照样留着）
        // sin)  / sin    -> [SIN]
        // ```
        let mut funcs: Vec<Function> = Vec::new();
        loop {
            match self.peek().map(tag) {
                Some(f) if is_unary_fn(f) => {
                    funcs.push(f);
                    self.take();
                }
                _ => break,
            }
        }
        let mut node = self.atom();
        for f in funcs.into_iter().rev() {
            // 函数只作用于紧跟的一个原子（所以 `sin^2` 的 `sin` 没有操作数、照样留着）
            node = Node::un(f, node);
        }
        node
    }
}

fn flatten(n: &Node, out: &mut Vec<Token>) {
    if n.op == Const {
        out.push(Token::constant(n.value));
        return;
    }
    out.push(Token::op(n.op));
    for k in &n.kids {
        if let Some(k) = k {
            flatten(k, out);
        }
    }
}

/// 文本 -> 前缀 token 列表。
pub fn parse(text: &str) -> Vec<Token> {
    let toks = lex(text);
    if toks.is_empty() {
        return Vec::new();
    }
    let mut p = Parser { t: toks, i: 0, depth: 0 };
    let root = p.expr();
    let mut out = Vec::new();
    if let Some(root) = root {
        flatten(&root, &mut out);
    }
    out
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

/// 幂：`powf` 的 NaN/inf 行为与原实现一致（负底 + 分数指数 -> NaN）。
fn m_pow(a: f64, b: f64) -> f64 {
    a.powf(b)
}

/// `log10`：**就是 libm 的 `log10`**（二进制 tag 10 → GOT `0x9bc270` = `log10`）。
///
/// ⚠️ 2026-11 更正（`docs/06-verification.md` (6-30)，unicorn 逐位）：`log(0) = -inf`、`log(-0.0) = -inf`、
/// `log(-1) = NaN`。旧版本这里写的是「`v <= 0` → NaN」，来源是
/// `analysis/emu.py` 把导入映射到 **python 的 `math`**——python 对 `log10(0)`
/// 是**抛异常**、被 `_safe` 兜成 NaN；真 libm 是**返回 `-inf`**。
/// 也就是说那一条是 **oracle 的假象**，不是二进制的行为。
pub(crate) fn m_log10(v: f64) -> f64 {
    v.log10()
}

/// 自然对数：同 [`m_log10`]（tag 11 → GOT `0x9bbec0` = libm `log`）。
pub(crate) fn m_ln(v: f64) -> f64 {
    v.ln()
}

/// 前缀序列求值。`dy` 在游戏里永远传 0。
pub fn eval(tokens: &[Token], x: f64, y: f64, dy: f64) -> f64 {
    let mut i = 0usize;
    ev(tokens, &mut i, x, y, dy)
}

fn ev(tokens: &[Token], i: &mut usize, x: f64, y: f64, dy: f64) -> f64 {
    if *i >= tokens.len() {
        return 0.0; // 序列不足时原程序返回 0
    }
    let t = tokens[*i];
    *i += 1;
    match t.tag {
        VarX => return x,
        VarY => return y,
        VarDy => return dy,
        Const => return t.value,
        UnaryMinus => return -ev(tokens, i, x, y, dy),
        Sqrt => return m_sqrt(ev(tokens, i, x, y, dy)),
        Log => return m_log10(ev(tokens, i, x, y, dy)), // log10，且 0 -> NaN
        Ln => return m_ln(ev(tokens, i, x, y, dy)),
        Exp => return ev(tokens, i, x, y, dy).exp(),
        Abs => return ev(tokens, i, x, y, dy).abs(),
        Sin => return ev(tokens, i, x, y, dy).sin(),
        Cos => return ev(tokens, i, x, y, dy).cos(),
        Tan => return ev(tokens, i, x, y, dy).tan(),
        _ => {}
    }
    let a = ev(tokens, i, x, y, dy);
    let b = ev(tokens, i, x, y, dy);
    match t.tag {
        Add => a + b,
        Sub => a - b,
        Mul => a * b,
        Divide => m_div(a, b),
        Pow => m_pow(a, b),
        LeftBracket | RightBracket => a, // 括号不应到达这里
        _ => 0.0,
    }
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
// **随机源不可复现**（这是它们只能做到「观测」档的根本原因，不是偷懒）：
// 三条全走 `rand` crate 的线程 RNG —— 槽 `0x9bb290` → `0x750180`（`thread_rng`）、
// `0x9bbe90` → `0x750700`、`0x9bbe98` → `0x751610`、`0x9bbea0` → `0x750270`、
// `0x9bb298` → `0x750710`。所以**值级对拍做不到**（同输入两次运行输出不同）；
// 能做的是把**控制流 + 常量表**复原成可测试的形状：随机数由调用方注入。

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

/// `FunctionRandomizer`（原版 `math_function` 模块里的随机化器）。
///
/// 它是 AI 进化（`GraphwarFunctionEvolutionator`）那一侧的工具：把函数 token 流随机补全 /
/// 随机改一段 / 随机生成一段。**玩家侧不会用到**（`docs/13`）。
pub struct FunctionRandomizer;

impl FunctionRandomizer {
    /// `FunctionRandomizer::adjust_tokens`（Linux **`0x4ee0e0`** / arm64 `0x447390`，620 B）
    ///
    /// 把「缺操作数」的前缀 token 流**随机补全**：补 `1 + Σ TOKEN_ARITY[tag]` 个 token。
    ///
    /// 指令锚（x86-64 Linux，**逐条**）：
    ///  * `0x4ee120 mov r9,[rax+r8]` + `0x4ee124 add r14d,[r10+r9*4]`（`r10 = 0x1c47d0`）
    ///    ⇒ 权重表 [`TOKEN_ARITY`]；`0x4ee13a test r14d` / `0x4ee13d jg` ⇒ `Σ <= 0` 时**一个都不补**
    ///  * `0x4ee240..0x4ee251`：`imul 0x51eb851f / shr 0x24 / imul 0x32 / sub` = **`rand % 50`**
    ///  * `0x4ee254 cmp r12d,0x19`（25）+ `0x4ee258 jae` ⇒ **`r%50 < 25` 走常量分支**
    ///  * `0x4ee26e mulsd xmm0,[0x19f758]` ⇒ 常量 = `rand_f64 × 10.2`（[`ADJUST_CONST_RANGE`]）；
    ///    `0x4ee2a3 mov r12d,0x11` ⇒ tag **17 = `Const`**
    ///  * `0x4ee2c0 cmp r12d,0x2a`（42）+ `0x4ee2ce cmovb r12,0` ⇒ `r%50 < 42` 推 **`VarX`(0)**，
    ///    否则推 **`flag`**（`rsi & 1`）⇒ `flag = true` 时那一档是 **`VarY`(1)**，否则仍是 `VarX`
    ///  * `0x4ee180..0x4ee1a2` 推入 `Vec<Token>`；`0x4ee303..0x4ee30e` 把 Vec 头（cap/ptr/len）
    ///    **按值返回**（`sret` 在 `rdi`）
    ///
    /// ⚠️ **未解（K3，不编）**：
    ///  1. `0x4ee2f7..0x4ee2ff` 的 `inc r11 / cmp r11,r13 / ja / mov [rbx+0x10],r11` 是
    ///     `Vec::truncate(new_len)` 形状，但 `new_len`（`r11` 的初值）与 `0x4ee320` 那条分支
    ///     **没解出来** ⇒ 本实现**不做**截断，只做"补全"。
    ///  2. 随机源 = `rand` crate 的 `thread_rng`（不可复现）⇒ 随机数**注入**进来，便于单测；
    ///     **不**声称与真机同一随机序列（也不可能）。
    pub fn adjust_tokens<F, G>(
        tokens: &mut Vec<Token>,
        flag: bool,
        mut rand_u64: F,
        mut rand_f64: G,
    ) -> Vec<Token>
    where
        F: FnMut() -> u64,
        G: FnMut() -> f64,
    {
        // `1 + Σ arity`（`0x4ee124`）；`<= 0` 时一个都不补（`0x4ee13d jg`）
        let mut missing: i32 = 1;
        for t in tokens.iter() {
            missing += TOKEN_ARITY[t.tag as usize];
        }
        if missing > 0 {
            for _ in 0..missing {
                // `rand % 50`（`0x4ee240..0x4ee251` 的乘法取模序列）
                let r = (rand_u64() % 50) as u32;
                if r < 25 {
                    // 常量分支：`tag = 17`、`value = rand_f64 × 10.2`
                    tokens.push(Token::constant(rand_f64() * ADJUST_CONST_RANGE));
                } else if r < 42 {
                    // `cmovb` 那一臂 ⇒ tag = 0（VarX）
                    tokens.push(Token::op(Function::VarX));
                } else {
                    // 否则 tag = `flag`（0 = VarX / 1 = VarY）
                    tokens.push(Token::op(if flag { Function::VarY } else { Function::VarX }));
                }
            }
        }
        // 返回 Vec 的按值副本（`0x4ee303..0x4ee30e` 拷 {cap,ptr,len} 到 sret）
        tokens.clone()
    }

    /// `FunctionRandomizer::create_random_region`（Linux **`0x4ef020`** / arm64 `0x448160`，784 B）
    ///
    /// 随机生成一段 token（**不保证语法完整**，之后由 `adjust_tokens` 补全）。
    ///
    /// * 长度 = `Normal(10.0, 5.0)` 取样后截断成 `i32`（`.rodata` 槽存 `(10.0, 5.0)`，**逐位**）；
    ///   `< 1` 返回空 `Vec`；
    /// * 每个 token：`r = rand_u32 % 85`，按累计区间分档（**观测**，arm64 `0xc0c0c0c1` 乘法取模序列）：
    ///
    /// | `r` | token |
    /// |---|---|
    /// | `0..=10` | `Const(Normal(0.0, 10.2))`（槽存 `(0.0, 10.2)`，**逐位**） |
    /// | `11..=16` | `VarX` |
    /// | `17..=20` | `flag ? VarY : VarX` |
    /// | `21..=30` / `31..=35` / `36..=46` / `47..=53` / `54..=55` | `Add` / `Sub` / `Mul` / `Divide` / `Pow` |
    /// | `56` / `57` / `58` | `Sqrt` / `Log` / `Ln`（`r - 47`） |
    /// | `59..=64` / `65..=71` | `Exp` / `Abs` |
    /// | `72..=78` / `79..=83` / `84` | `Sin` / `Cos` / `Tan` |
    ///
    /// 随机源在原版是 `rand` 的线程 RNG（不可复现），这里注入：`rand_u32` 给整数、
    /// `rand_normal(mean, std_dev)` 给正态分布样本。
    pub fn create_random_region<U, N>(flag: bool, mut rand_u32: U, mut rand_normal: N) -> Vec<Token>
    where
        U: FnMut() -> u32,
        N: FnMut(f64, f64) -> f64,
    {
        let len = rand_normal(10.0, 5.0) as i32;
        let mut out = Vec::new();
        if len < 1 {
            return out;
        }
        for _ in 0..len {
            let r = rand_u32() % 85;
            let tok = match r {
                0..=10 => Token::constant(rand_normal(0.0, ADJUST_CONST_RANGE)),
                11..=16 => Token::op(Function::VarX),
                17..=20 => Token::op(if flag { Function::VarY } else { Function::VarX }),
                21..=30 => Token::op(Function::Add),
                31..=35 => Token::op(Function::Sub),
                36..=46 => Token::op(Function::Mul),
                47..=53 => Token::op(Function::Divide),
                54..=55 => Token::op(Function::Pow),
                56 => Token::op(Function::Sqrt),
                57 => Token::op(Function::Log),
                58 => Token::op(Function::Ln),
                59..=64 => Token::op(Function::Exp),
                65..=71 => Token::op(Function::Abs),
                72..=78 => Token::op(Function::Sin),
                79..=83 => Token::op(Function::Cos),
                _ => Token::op(Function::Tan),
            };
            out.push(tok);
        }
        out
    }

    /// `FunctionRandomizer::mutate_fine_tune`（Linux **`0x4ee720`** / arm64 `0x4478bc`，704 B 量级）
    ///
    /// 微调：在**叶子 token**（`VarX` / `VarY` / `Const`）里随机挑一个下手（**观测**）。
    ///
    /// * 没有叶子 ⇒ 原样返回；
    /// * 挑中 `Const`：`rand_u32` 符号位为 0（50 %）⇒ `v × (1 + Normal(0, 1))`（缩放），
    ///   否则换成 `Normal(0, 10.2)` 的新常量；
    /// * 挑中变量：先在该位置**前插**一个 `Const(Normal(0, 10.2))`，再在**更前面**插一个二元算子
    ///   （前缀式 ⇒ 得到 `op const var`）。算子选择：符号位为 0 ⇒ `Add`；否则再抽一次，
    ///   符号位为 0 ⇒ `Divide`，否则 `Mul`。
    ///
    /// 随机源注入（原版是线程 RNG）：`rand_usize` 选叶子，`rand_u32` 判符号位，`rand_normal` 取正态样本。
    pub fn mutate_fine_tune<U, S, N>(
        tokens: &mut Vec<Token>,
        mut rand_u32: U,
        mut rand_usize: S,
        mut rand_normal: N,
    ) -> Vec<Token>
    where
        U: FnMut() -> u32,
        S: FnMut() -> usize,
        N: FnMut(f64, f64) -> f64,
    {
        let is_leaf =
            |t: &Token| matches!(t.tag, Function::VarX | Function::VarY | Function::Const);
        let count = tokens.iter().filter(|t| is_leaf(t)).count();
        if count == 0 {
            return tokens.clone();
        }
        let k = rand_usize() % count;
        let idx = tokens
            .iter()
            .enumerate()
            .filter(|(_, t)| is_leaf(t))
            .nth(k)
            .map(|(i, _)| i)
            .expect("k < count");
        if tokens[idx].tag == Function::Const {
            let v = tokens[idx].value;
            if rand_u32() & 0x8000_0000 == 0 {
                let n = rand_normal(0.0, 1.0);
                tokens[idx] = Token::constant(v * (1.0 + n));
            } else {
                tokens[idx] = Token::constant(rand_normal(0.0, ADJUST_CONST_RANGE));
            }
        } else {
            let c = rand_normal(0.0, ADJUST_CONST_RANGE);
            tokens.insert(idx, Token::constant(c));
            let op = if rand_u32() & 0x8000_0000 == 0 {
                Function::Add
            } else if rand_u32() & 0x8000_0000 == 0 {
                Function::Divide
            } else {
                Function::Mul
            };
            tokens.insert(idx, Token::op(op));
        }
        tokens.clone()
    }

    /// `FunctionRandomizer::mutate_function`（Linux **`0x4ee3a0`** / arm64 `0x4475fc`，704 B）
    ///
    /// 子代变异的总入口（**观测**）：
    ///
    /// 1. 抽一个 `u32`，**符号位为 1（50 %）** ⇒ 走 [`Self::mutate_fine_tune`] 直接返回；
    /// 2. 否则「换一段」：`tokens.len() < 20` 时先 [`Self::create_random_region`] 生成替换段，
    ///    否则替换段为空（= 纯删除）；
    ///    * `tokens` 为空 ⇒ 整个换成替换段；
    ///    * 否则 `start = rand % len`、`end = start + rand % (len - start)`，
    ///      `splice(start..end, 替换段)`（`end` 取不到 `len`，所以右端至少留一个）；
    /// 3. 最后交给 [`Self::adjust_tokens`] 补全缺的操作数并返回。
    ///
    /// 随机源注入；`rand_u64` / `rand_f64` 只给 `adjust_tokens` 用。
    pub fn mutate_function<U, S, N, F, G>(
        tokens: &mut Vec<Token>,
        flag: bool,
        mut rand_u32: U,
        mut rand_usize: S,
        rand_normal: N,
        rand_u64: F,
        rand_f64: G,
    ) -> Vec<Token>
    where
        U: FnMut() -> u32,
        S: FnMut() -> usize,
        N: FnMut(f64, f64) -> f64,
        F: FnMut() -> u64,
        G: FnMut() -> f64,
    {
        if rand_u32() & 0x8000_0000 != 0 {
            return Self::mutate_fine_tune(tokens, rand_u32, rand_usize, rand_normal);
        }
        let replacement = if tokens.len() < 20 {
            Self::create_random_region(flag, rand_u32, rand_normal)
        } else {
            Vec::new()
        };
        if tokens.is_empty() {
            *tokens = replacement;
        } else {
            let start = rand_usize() % tokens.len();
            let end = start + rand_usize() % (tokens.len() - start);
            tokens.splice(start..end, replacement);
        }
        Self::adjust_tokens(tokens, flag, rand_u64, rand_f64)
    }
}

pub(crate) use m_hypot as hypot;

// ---------------------------------------------------------------------------
// 4. `math_function::MathFunction` —— 原版那个**类型**本身
// ---------------------------------------------------------------------------
//
// 前面几节全是自由函数（`lex` / `parse` / `eval`），因为**它们**在原版里就是自由函数。
// 但原版 `math_function` 里还有两条**方法**（arm64 2.0.60 `.symtab` 真名）：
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

/// 原版 `math_function::MathFunction`：**一条前缀 token 序列**（= 一个可绘制的函数）。
///
/// 存在的理由不是"包装一下更好看"，而是：原版这两个函数（[`MathFunction::remove_offset`] /
/// [`MathFunction::to_string_recursive`]）是**类型上的方法**，而 `fixtures/function_coverage.tsv`
/// 的 P1 判据要求"同名函数在**同一个 impl 类型**下"才算函数级复原（否则只能到 F2）。
#[derive(Debug, Clone, Default, PartialEq)]
pub struct MathFunction {
    tokens: Vec<Token>,
}

/// 一元算子集合 = 二进制 `0x4ebc45 mov eax,0x1fe20` + `0x4ebc4a bt rax,rbp` 的**立即数位掩码**
/// （bit{5,9,10,11,12,13,14,15,16} = `NEG`/`SQRT`/`LOG`/`LN`/`EXP`/`ABS`/`SIN`/`COS`/`TAN`）。
fn is_unary_tag(tag: Function) -> bool {
    matches!(
        tag,
        UnaryMinus | Sqrt | Log | Ln | Exp | Abs | Sin | Cos | Tan
    )
}

/// 叶子集合 = 二进制 `0x4ebc50 mov eax,0xe0007` + `0x4ebc55 bt rax,rbp` 的立即数位掩码
/// （bit{0,1,2,17,18,19} = `VAR_X`/`VAR_Y`/`VAR_DY`/`CONST`/`LEFT_BRACKET`/`RIGHT_BRACKET`）。
///
/// ⇒ 剩下的 tag 只有 5 个（`ADD`/`SUB`/`MUL`/`DIV`/`POW`）走二元臂，
/// 括号是**叶子**（不配对、不被剥掉），含变量不折。
fn is_leaf_tag(tag: Function) -> bool {
    matches!(
        tag,
        VarX | VarY | VarDy | Const | LeftBracket | RightBracket
    )
}

impl MathFunction {
    /// ⚠️ **故意不叫 `new`**：原版 `MathFunction::new` 是真名 `0x4ed670`（= 解析器那条，
    /// 我方对应物是自由函数 [`parse`]），这里若多一个 `fn new`，`tools/function_coverage.py`
    /// 的 P1 判据会把 `0x4ed670` 那行从 F2 假抬成 F1（那是"登记/同名"不是"实现"）。
    pub fn from_tokens(tokens: Vec<Token>) -> Self {
        Self { tokens }
    }

    /// 文本 → 函数（= [`parse`]）。
    pub fn from_text(text: &str) -> Self {
        Self { tokens: parse(text) }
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

    /// 求值（= [`eval`]，`x`/`y`/`dy` 三个自变量）。
    pub fn eval(&self, x: f64, y: f64, dy: f64) -> f64 {
        eval(&self.tokens, x, y, dy)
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
    /// 已知边界差异（**不是我方 bug，是既有差异**）：真求值器 `0x4eb9d0` 对 tag 18/19
    /// （`(`/`)`）走 `cmp rax,0x11 ; ja` ⇒ **panic**，而我方 [`ev`] 对它们返回左操作数。
    /// `parse()` 的产物里不含括号 token，所以这条差异在本函数上观测不到；若要统一得动
    /// [`ev`] 的语义（会牵动弹道/评分路径），不在本条函数范围内。
    pub fn remove_offset(&mut self) {
        let mut len = self.tokens.len(); // 4eb83b
        while len != 0 {
            // 4eb83f（首次）+ 4eb8e7（jne 回跳）
            let first = self.tokens[0].tag; // 4eb864
            if !matches!(first, Add | Sub) {
                return; // 4eb868 add -3 / cmp 2 / jae
            }
            let mut n = 1usize; // 4eb870
            ev(&self.tokens, &mut n, 0.0, 0.0, 0.0); // 4eb878..4eb887（返回值丢弃）
            if n != len - 1 {
                return; // 4eb890..4eb897
            }
            if self.tokens[len - 1].tag != Const {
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
        /// 这就是 `simplify_recursive` 折叠时用的那个算子本体，也是 [`ev`]（`0x4eb9d0`）
        /// 内联掉的东西 —— 判据是 `.rodata` 同一张 18 项相对跳表 **`0x1c3c24`**：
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
        /// ⇒ 源码里是同一行，也就是说源码层只有**一个** match，被内联了一次
        /// （详见 `simplify_recursive` 的注释与 `docs/06-verification.md` (6-169.3)）。
        pub fn evaluate_token(t: &Token, a: f64, b: f64) -> f64 {
            match t.tag {
                VarX | VarY | VarDy => 0.0,
                Add => a + b,
                Sub => a - b,
                UnaryMinus => -a,
                Mul => a * b,
                Divide => m_div(a, b),
                Pow => m_pow(a, b),
                Sqrt => m_sqrt(a),
                Log => m_log10(a),
                Ln => m_ln(a),
                Exp => a.exp(),
                Abs => a.abs(),
                Sin => a.sin(),
                Cos => a.cos(),
                Tan => a.tan(),
                Const => t.value,
                // 原版这里是 `_ => panic!("Invalid token ")`：`LeftBracket`/`RightBracket`
                // 永远走不到（调用方的 leaf 判定先返回），但 match 的兜底臂在机器码里
                // **真实存在**（`0x4eb927 ja 0x4eb996`），所以照写。
                LeftBracket | RightBracket => panic!("Invalid token "),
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

            if is_unary_tag(t.tag) {
                // 0x4ebcba call 0x4ebbe0
                let sub = Self::simplify_recursive(tokens, i);
                if sub.len() == 1 && sub[0].tag == Const {
                    // 0x4ebcd4 cmp dword [r14],0x11 ⇒ 跳表 0x1c3cb4 ⇒ 0x4ebfab 写回 CONST
                    out.push(Token::constant(Self::evaluate_token(&t, sub[0].value, 0.0)));
                    return out;
                }
                // 0x4ebd08..：push(op) 后 extend(子式)（子式**保留**）
                out.push(t);
                out.extend_from_slice(&sub);
                return out;
            }

            if is_leaf_tag(t.tag) {
                // 0x4ebc5f..0x4ebc96：叶子原样返回（len = 1）
                out.push(t);
                return out;
            }

            // 二元（ADD/SUB/MUL/DIV/POW）：0x4ebd87 左、0x4ebda2 右
            let left = Self::simplify_recursive(tokens, i);
            let right = Self::simplify_recursive(tokens, i);
            if left.len() == 1
                && right.len() == 1
                && left[0].tag == Const
                && right[0].tag == Const
            {
                // 0x4ebde3 call 0x4eb920
                out.push(Token::constant(Self::evaluate_token(
                    &t,
                    left[0].value,
                    right[0].value,
                )));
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

    fn tags(text: &str) -> Vec<u32> {
        parse(text).iter().map(|t| t.tag as u32).collect()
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

    /// 无主的 `)`：**跳过、继续解析**（真解析器 `0x4ed670` 的实测值，
    /// `docs/06-verification.md` (6-24)；13 条全集见 `tests/parse_stray_paren.rs`）。
    #[test]
    fn stray_close_paren_is_skipped() {
        assert_eq!(tags("x)"), vec![0]);
        assert_eq!(tags("x)+1"), vec![3, 0, 17]);
        assert_eq!(tags("(x)+1)"), vec![3, 0, 17]);
        assert_eq!(tags("x)+2"), vec![3, 0, 17]);
        assert_eq!(tags("sin(x))"), vec![14, 0]);
        // 跳过之后仍然**隐式乘法**（真解析器：`x)2 -> [MUL, VAR_X, CONST]`）
        assert_eq!(tags("x)2"), vec![6, 0, 17]);
        assert_eq!(tags("sin(x))2"), vec![6, 14, 0, 17]);
        assert_eq!(tags("x)*2"), vec![6, 0, 17]);
        assert_eq!(tags("x)+"), vec![3, 0, 17]);
        assert_eq!(tags("x))"), vec![0]);
        // 跳过之后 `^` 作用在**整条式子**上（是整条子表达式结束，不是最近一个乘子结束）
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
        assert_eq!(toks[0].tag, Sub, "根是 SUB");
        assert_eq!(toks[1].tag, Add, "左子是 ADD");
        assert_eq!(toks.last().unwrap().tag, Const);
        assert_eq!(toks.last().unwrap().value, 4.323);
    }

    /// **函数链后面紧跟 `-`：整条链被丢掉，`-` 当一元负号**（`docs/03` §14）。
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
        // `^` 的右操作数位置是 **prefixed** 层：负号只吃 primary，`^2` 留在外层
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
mod denom_randomizer_tests {
    //! T108：`FunctionRandomizer::adjust_tokens`（linux `0x4ee0e0` / arm64 `0x447390`）。
    //!
    //! 期望值来源 = **反汇编读出的常量/分支**，不是"我方输出"：
    //!  * 权重表 `.rodata 0x1c47d0`（20 × int32）⇒ `1 + Σ arity` 决定补几个
    //!  * `rand % 50` 的两个阈值：`0x4ee254 cmp 0x19`（25）、`0x4ee2c0 cmp 0x2a`（42）
    //!  * 常量系数 `.rodata 0x19f758` = `10.2`；常量 token 的 tag = `0x11`（17 = `Const`）
    //!  * 非终态 tag：`cmovb` 那一臂给 0（`VarX`），否则给 `flag`（0/1 = `VarX`/`VarY`）
    //!
    //! 随机源真机是 `rand` 的 `thread_rng`（不可复现）⇒ 这里**注入**确定性假 RNG。
    use super::*;

    fn arity_sum(tokens: &[Token]) -> i32 {
        tokens.iter().map(|t| TOKEN_ARITY[t.tag as usize]).sum()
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
        let mut toks = vec![Token::op(Function::Add)]; // Σ = 1 ⇒ 补 1 + 1 = 2 个
        let mut seq = [24_u64, 30].into_iter(); // 24 < 25 ⇒ 常量分支；30 ∈ [25,42) ⇒ VarX
        let mut f = || seq.next().unwrap();
        let out = FunctionRandomizer::adjust_tokens(&mut toks, false, &mut f, || 2.5);
        assert_eq!(out.len(), 3, "补完应是 1 + 2 个 token");
        // 第 1 个补的是常量：`rand_f64 × 10.2`（`0x4ee26e mulsd`），tag = 17
        assert_eq!(out[1].tag, Function::Const);
        assert_eq!(out[1].value, 2.5 * ADJUST_CONST_RANGE);
        assert_eq!(out[1].value, 25.5);
        // 第 2 个补的是 VarX（`r%50 ∈ [25,42)` ⇒ `cmovb` 给 0）
        assert_eq!(out[2].tag, Function::VarX);
        // 返回值是 Vec 的**副本**（`0x4ee303..0x4ee30e` 拷头）
        assert_eq!(out.len(), toks.len());
    }

    #[test]
    fn adjust_tokens_third_branch_uses_the_flag() {
        // r%50 >= 42 ⇒ tag = flag：flag=false ⇒ VarX，flag=true ⇒ VarY
        let mk = |flag: bool| {
            let mut toks = vec![Token::op(Function::Add)];
            let mut seq = [49_u64, 49].into_iter();
            let mut f = || seq.next().unwrap();
            FunctionRandomizer::adjust_tokens(&mut toks, flag, &mut f, || 0.0)
        };
        assert_eq!(mk(false)[1].tag, Function::VarX);
        assert_eq!(mk(true)[1].tag, Function::VarY);
    }

    #[test]
    fn adjust_tokens_leaves_complete_expressions_alone() {
        let mut toks = parse("sin(x)+1");
        let before = toks.clone();
        let mut called = 0;
        let out = FunctionRandomizer::adjust_tokens(
            &mut toks,
            true,
            || {
                called += 1;
                0
            },
            || 0.0,
        );
        assert_eq!(out, before, "Σ = -1 时不该补任何 token");
        assert_eq!(called, 0, "`0x4ee13d jg`：Σ <= 0 时连随机数都不取");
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
        tokens.iter().map(|t| t.tag as u64).collect()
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
        assert_eq!(v[0].value, 8.0, "留下的必须是**中间**那个 8，不是末位的 3");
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
        assert_eq!(add.tag, Function::Add);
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

    const TRUTH: &str = include_str!("../fixtures/simplify_truth.tsv");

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
                Token {
                    tag: tag_of(t.parse().unwrap()),
                    value: f64::from_bits(u64::from_str_radix(&b[2..], 16).unwrap()),
                }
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
    fn simplify_recursive_is_bit_exact_against_0x4ebbe0() {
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
                assert_eq!(g.tag, w.tag, "{id}: 第 {k} 个 token 的 tag 不同");
                assert_eq!(
                    g.value.to_bits(),
                    w.value.to_bits(),
                    "{id}: 第 {k} 个 token 的 value 位型不同（我方 {:?} / 二进制 0x{:016x}）",
                    g.value,
                    w.value.to_bits()
                );
            }
            if got.len() == 1 && got[0].tag == Const && want.len() == 1 {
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
        assert_eq!(got[0].value.to_bits(), 6.0f64.to_bits(), "真值 MUL(2,3) = 6.0");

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
            got[0].value.to_bits(),
            6.0f64.to_bits(),
            "输入改 1 ulp 后仍与真值相同 ⇒ 判据是空的"
        );
        assert_eq!(
            got[0].value.to_bits(),
            (2.0f64 * one_ulp_up).to_bits(),
            "扰动后必须等于 mulsd 的结果"
        );
    }

    /// 两个集合的**位掩码立即数**与机器码逐位相同（`0x4ebc45` / `0x4ebc50`）。
    #[test]
    fn operator_sets_are_the_two_immediates_from_the_machine_code() {
        let all = [
            VarX, VarY, VarDy, Add, Sub, UnaryMinus, Mul, Divide, Pow, Sqrt, Log, Ln, Exp,
            Abs, Sin, Cos, Tan, Const, LeftBracket, RightBracket,
        ];
        let mut unary = 0u32;
        let mut leaf = 0u32;
        for t in all {
            if is_unary_tag(t) {
                unary |= 1 << (t as u32);
            }
            if is_leaf_tag(t) {
                leaf |= 1 << (t as u32);
            }
            assert!(
                !(is_unary_tag(t) && is_leaf_tag(t)),
                "两个集合不许相交（机器码是两支互斥的 bt）"
            );
        }
        assert_eq!(unary, 0x1fe20, "`0x4ebc45 mov eax,0x1fe20`");
        assert_eq!(leaf, 0xe0007, "`0x4ebc50 mov eax,0xe0007`");
        // 剩下的必须是 5 个二元算子（没有第 20 种可能）
        let binary: Vec<Function> = all
            .iter()
            .copied()
            .filter(|t| !is_unary_tag(*t) && !is_leaf_tag(*t))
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
            toks.iter().map(|t| t.tag as u64).collect::<Vec<_>>(),
            vec![Add as u64, Mul as u64, Const as u64, Const as u64, Const as u64],
            "解析器不折叠（docs/06-verification.md (6-125.4a) 的值级读数：真解析器给 5 个 token）"
        );
        let mut i = 0;
        let folded = MathFunction::simplify_recursive(&toks, &mut i);
        assert_eq!(folded.len(), 1, "折叠才是把 5 个 token 压成 1 个");
        assert_eq!(folded[0].tag, Const);
        assert_eq!(folded[0].value.to_bits(), 7.0f64.to_bits());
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
        assert_eq!(got[0].value.to_bits(), 0x401b_ffff_ffff_ffff);
        assert_ne!(got[0].value.to_bits(), 7.0f64.to_bits());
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
        assert_eq!(got[0].value.to_bits(), 16.0f64.to_bits());
        // sqrt(-1) 是 `sqrtsd` 给的**负** NaN
        let mut i = 0;
        let got = MathFunction::simplify_recursive(
            &vec![Token::op(Sqrt), Token::constant(-1.0)],
            &mut i,
        );
        assert_eq!(got[0].value.to_bits(), 0xfff8_0000_0000_0000);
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
        assert_eq!(got.iter().map(|t| t.tag).collect::<Vec<_>>(), vec![Add, VarX, Const]);
        assert_eq!(got[2].value.to_bits(), 6.0f64.to_bits(), "右子式必须已折成 CONST(6)");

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
        assert_eq!(got.iter().map(|t| t.tag).collect::<Vec<_>>(), vec![Add, Const]);
        assert_eq!(got[1].value.to_bits(), 3.0f64.to_bits());
    }
}

#[cfg(test)]
mod randomizer_region_tests {
    //! `create_random_region` / `mutate_fine_tune` / `mutate_function` 的控制流（随机源注入）。
    use super::*;

    /// 把一串预置整数喂给 `rand_u32`。
    fn u32s(v: Vec<u32>) -> impl FnMut() -> u32 {
        let mut it = v.into_iter();
        move || it.next().expect("rand_u32 用尽")
    }
    fn usizes(v: Vec<usize>) -> impl FnMut() -> usize {
        let mut it = v.into_iter();
        move || it.next().expect("rand_usize 用尽")
    }
    /// 预置正态样本序列，并记录每次被问的 `(mean, std)`。
    fn normals(v: Vec<f64>) -> impl FnMut(f64, f64) -> f64 {
        let mut it = v.into_iter();
        move |_, _| it.next().expect("rand_normal 用尽")
    }

    #[test]
    fn region_length_comes_from_normal_10_5_and_truncates() {
        let mut asked = Vec::new();
        let toks = FunctionRandomizer::create_random_region(false, u32s(vec![11, 11]), |m, s| {
            asked.push((m, s));
            2.9
        });
        assert_eq!(asked, vec![(10.0, 5.0)]);
        assert_eq!(toks.len(), 2, "2.9 as i32 = 2");
        // 非正长度 ⇒ 空
        assert!(FunctionRandomizer::create_random_region(false, u32s(vec![]), |_, _| 0.9).is_empty());
        assert!(FunctionRandomizer::create_random_region(false, u32s(vec![]), |_, _| -3.0).is_empty());
    }

    #[test]
    fn region_buckets_cover_all_85_values() {
        use Function::*;
        let cases: [(u32, Function); 16] = [
            (0, Const),
            (11, VarX),
            (17, VarX),
            (21, Add),
            (31, Sub),
            (36, Mul),
            (47, Divide),
            (54, Pow),
            (56, Sqrt),
            (57, Log),
            (58, Ln),
            (59, Exp),
            (65, Abs),
            (72, Sin),
            (79, Cos),
            (84, Tan),
        ];
        for (r, want) in cases {
            // 各档边界两端 + `% 85` 回绕
            let toks = FunctionRandomizer::create_random_region(false, u32s(vec![r + 85]), |m, _| {
                if m == 10.0 { 1.0 } else { 7.5 }
            });
            assert_eq!(toks.len(), 1);
            assert_eq!(toks[0].tag, want, "r={r}");
            if want == Const {
                assert_eq!(toks[0].value, 7.5);
            }
        }
        // 档位边界：每一档的最后一个值
        let edge: [(u32, Function); 8] = [
            (10, Const),
            (16, VarX),
            (30, Add),
            (35, Sub),
            (46, Mul),
            (53, Divide),
            (55, Pow),
            (83, Cos),
        ];
        for (r, want) in edge {
            let toks = FunctionRandomizer::create_random_region(false, u32s(vec![r]), |_, _| 1.0);
            assert_eq!(toks[0].tag, want, "r={r}");
        }
        // 17..=20 档由 flag 决定
        let y = FunctionRandomizer::create_random_region(true, u32s(vec![20]), |_, _| 1.0);
        assert_eq!(y[0].tag, Function::VarY);
        let x = FunctionRandomizer::create_random_region(false, u32s(vec![20]), |_, _| 1.0);
        assert_eq!(x[0].tag, Function::VarX);
    }

    #[test]
    fn fine_tune_without_leaves_is_identity() {
        let mut toks = vec![Token::op(Function::Add), Token::op(Function::Sin)];
        let out = FunctionRandomizer::mutate_fine_tune(
            &mut toks,
            u32s(vec![]),
            usizes(vec![]),
            normals(vec![]),
        );
        assert_eq!(out, vec![Token::op(Function::Add), Token::op(Function::Sin)]);
    }

    #[test]
    fn fine_tune_const_scales_or_replaces() {
        // 叶子：[Const 2.0]；符号位 0 ⇒ 缩放 2 × (1 + 0.5) = 3
        let mut a = vec![Token::constant(2.0)];
        FunctionRandomizer::mutate_fine_tune(&mut a, u32s(vec![0]), usizes(vec![0]), normals(vec![0.5]));
        assert_eq!(a, vec![Token::constant(3.0)]);
        // 符号位 1 ⇒ 换成新的 Normal(0, 10.2) 样本
        let mut b = vec![Token::constant(2.0)];
        FunctionRandomizer::mutate_fine_tune(
            &mut b,
            u32s(vec![0x8000_0000]),
            usizes(vec![0]),
            normals(vec![-4.25]),
        );
        assert_eq!(b, vec![Token::constant(-4.25)]);
    }

    #[test]
    fn fine_tune_picks_the_kth_leaf() {
        // 叶子下标 0 / 2 / 3；`rand_usize % 3` = 2 ⇒ 第三个叶子（下标 3，Const）
        let mut t = vec![
            Token::op(Function::VarX),
            Token::op(Function::Add),
            Token::constant(1.0),
            Token::constant(5.0),
        ];
        FunctionRandomizer::mutate_fine_tune(&mut t, u32s(vec![0]), usizes(vec![5]), normals(vec![1.0]));
        assert_eq!(t[3], Token::constant(10.0), "5 × (1 + 1)");
        assert_eq!(t[2], Token::constant(1.0));
    }

    #[test]
    fn fine_tune_variable_inserts_op_then_const_before_it() {
        let run = |signs: Vec<u32>| {
            let mut t = vec![Token::op(Function::VarX)];
            let out = FunctionRandomizer::mutate_fine_tune(
                &mut t,
                u32s(signs),
                usizes(vec![0]),
                normals(vec![3.5]),
            );
            out
        };
        // 第一次符号位 0 ⇒ Add
        assert_eq!(
            run(vec![0]),
            vec![Token::op(Function::Add), Token::constant(3.5), Token::op(Function::VarX)]
        );
        // 第一次 1、第二次 0 ⇒ Divide
        assert_eq!(run(vec![0x8000_0000, 0])[0], Token::op(Function::Divide));
        // 两次都是 1 ⇒ Mul
        assert_eq!(run(vec![0x8000_0000, 0x8000_0000])[0], Token::op(Function::Mul));
    }

    #[test]
    fn mutate_function_sign_bit_set_delegates_to_fine_tune() {
        let mut t = vec![Token::constant(2.0)];
        // 1) 符号位 1 → fine_tune；2) fine_tune 里再抽符号位 0 ⇒ 缩放
        let out = FunctionRandomizer::mutate_function(
            &mut t,
            false,
            u32s(vec![0x8000_0000, 0]),
            usizes(vec![0]),
            normals(vec![1.0]),
            || unreachable!("fine_tune 路径不碰 adjust_tokens"),
            || unreachable!(),
        );
        assert_eq!(out, vec![Token::constant(4.0)]);
    }

    #[test]
    fn mutate_function_splices_a_random_region_when_short() {
        // [x, +, 1]（len 3 < 20）：start = 1 % 3 = 1，end = 1 + 0 % 2 = 1 ⇒ 在下标 1 处插入替换段
        let mut t = vec![Token::op(Function::VarX), Token::op(Function::Add), Token::constant(1.0)];
        let out = FunctionRandomizer::mutate_function(
            &mut t,
            false,
            // 符号位 0；region 一个 token：r = 11 ⇒ VarX
            u32s(vec![0, 11]),
            usizes(vec![1, 0]),
            normals(vec![1.0]), // 长度 1
            || 0,
            || 0.0,
        );
        // 插入 VarX 后：[x, x, +, 1]；Σ = -1-1+1-1 = -2 ⇒ 不补
        assert_eq!(out.len(), 4);
        assert_eq!(out[1], Token::op(Function::VarX));
    }

    #[test]
    fn mutate_function_long_input_just_deletes_a_slice() {
        // len = 20 ⇒ 替换段为空：start = 2 % 20 = 2，end = 2 + 3 % 18 = 5 ⇒ 删 3 个
        let mut t: Vec<Token> = (0..20).map(|_| Token::op(Function::VarX)).collect();
        // 原 Σ = -20；删 3 个 VarX 后 Σ = -17 ⇒ `adjust_tokens` 不补
        let out = FunctionRandomizer::mutate_function(
            &mut t,
            false,
            u32s(vec![0]),
            usizes(vec![2, 3]),
            |_, _| unreachable!("len >= 20 时不生成新区域"),
            || 0,
            || 0.0,
        );
        assert_eq!(out.len(), 17);
    }

    #[test]
    fn mutate_function_empty_input_becomes_the_region() {
        let mut t: Vec<Token> = Vec::new();
        let out = FunctionRandomizer::mutate_function(
            &mut t,
            false,
            u32s(vec![0, 21]), // 符号位 0；region: Add
            usizes(vec![]),
            normals(vec![1.0]), // 长度 1
            // 单个 Add：Σ = +1 ⇒ 补 2 个；两次 r%50 = 30 ⇒ VarX
            {
                let mut it = [30_u64, 30].into_iter();
                move || it.next().unwrap()
            },
            || 0.0,
        );
        assert_eq!(
            out,
            vec![Token::op(Function::Add), Token::op(Function::VarX), Token::op(Function::VarX)]
        );
    }
}
