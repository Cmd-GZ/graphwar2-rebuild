# Reverse-Engineering Annotations: `src/math_function.rs`

- **Baseline source**: `master @ 670cee9f` (`src/math_function.rs`)
- **Current location**: `src/math_function.rs`
- **Migrated comment lines**: 363 full-line comments (194 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L3`

```rust
//! 原版 `math_function.rs`。文本由 [`MathFunction::new`]（Linux `0x4ed670`）
//! 经过正则匹配、片段解析、相邻词元改写、波兰式转换得到前缀序列。
//! 求值 `0x4eb9d0` 消费这条序列。见 `docs/03-function-language.md`。
```

### `L895–L903`

```rust
//! T108：`FunctionRandomizer::adjust_tokens`（linux `0x4ee0e0` / arm64 `0x447390`）。
//!
//! 期望值来源 = **反汇编读出的常量/分支**，不是"我方输出"：
//!  * 权重表 `.rodata 0x1c47d0`（20 × int32）⇒ `1 + Σ arity` 决定补几个
//!  * `rand % 50` 的两个阈值：`0x4ee254 cmp 0x19`（25）、`0x4ee2c0 cmp 0x2a`（42）
//!  * 常量系数 `.rodata 0x19f758` = `10.2`；常量 token 的 tag = `0x11`（17 = `Const`）
//!  * 非终态 tag：`cmovb` 那一臂给 0（`VarX`），否则给 `flag`（0/1 = `VarX`/`VarY`）
//!
//! 下面用注入分支样本检查边界。原版随机流另由工具对拍。
```

### `L1397–L1397`

```rust
//! `create_random_region` / `mutate_fine_tune` / `mutate_function` 的控制流（随机源注入）。
```

## Item & Inline Reverse-Engineering Comments

### `L19–L21` — fn normalize(mut text: String) -> String

```rust
// ---------------------------------------------------------------------------
// 1. MathFunction::new 的分词与相邻词元改写
// ---------------------------------------------------------------------------
```

### `L25` — `fn normalize(mut text: String) -> String`

```rust
// 0x4ed7ed 和 0x4ed850 均调用同一 replace::<&str> 特化。
```

### `L29` — fn lex(text: &str) -> Vec<Token>

```rust
/// 诊断用的原始词元投影。`-` 仍是二元减，隐式乘号尚未插入。
```

### `L39` — fn parse(text: &str) -> Vec<Token>

```rust
/// 文本 → 前缀 token。所有调用者与原版类型入口共用一次转换。
```

### `L44–L46`

```rust
// ---------------------------------------------------------------------------
// 3. 求值
// ---------------------------------------------------------------------------
```

### `L48–L52` — fn m_sqrt(x: f64) -> f64

```rust
/// `sqrt`：**就是 `sqrtsd`**（二进制 `0x4ebb26`：`xorps xmm0,xmm0` + `sqrtsd`）。
///
/// 不要特判负数：`sqrtsd` 对负数给的是**负 NaN**（`fff8000000000000`），
/// 而 `f64::NAN` 是正 NaN（`7ff8000000000000`）。逐位对拍 `docs/06-verification.md` (6-30)：
/// `sqrt(-1) → fff8000000000000`。
```

### `L57` — fn m_hypot(a: f64, b: f64) -> f64

```rust
/// 弦长：游戏用的是 `sqrt(a*a + b*b)`，不是真正的 `hypot`。
```

### `L62–L67` — fn m_div(a: f64, b: f64) -> f64

```rust
/// 除法：**就是 `divsd`**（二进制 `0x4ebb4e`：`divsd xmm5,xmm3`）。
///
/// 过去的特判（`b == 0` 时自己拼 `±inf` / `NaN`）是照搬上游 Python 参照实现
/// （Python 除零要抛异常，必须自己拼）；IEEE 的 `divsd` 本来就给
/// `1/0 = +inf`、`1/-0 = -inf`、`0/0 = -NaN`，逐位比特判更准
/// （特判把 `0/0` 拼成**正** NaN，而 `divsd` 给 `fff8000000000000`）。
```

### `L72` — fn m_pow(a: f64, b: f64) -> f64

```rust
/// 幂。Linux 原版经 `0x9bc278` 导入 `pow@GLIBC_2.2.5`。
```

### `L77–L83` — fn m_log10(v: f64) -> f64

```rust
/// `log10`：**就是 libm 的 `log10`**（二进制 tag 10 → GOT `0x9bc270` = `log10`）。
///
/// ⚠️ 2026-11 更正（`docs/06-verification.md` (6-30)，unicorn 逐位）：`log(0) = -inf`、`log(-0.0) = -inf`、
/// `log(-1) = NaN`。旧版本这里写的是「`v <= 0` → NaN」，来源是
/// `analysis/emu.py` 把导入映射到 **python 的 `math`**——python 对 `log10(0)`
/// 是**抛异常**、被 `_safe` 兜成 NaN；真 libm 是**返回 `-inf`**。
/// 也就是说那一条是 **oracle 的假象**，不是二进制的行为。
```

### `L88` — fn m_ln(v: f64) -> f64

```rust
/// 自然对数：同 [`m_log10`]（tag 11 → GOT `0x9bbec0` = libm `log`）。
```

### `L93` — fn eval(tokens: &[Token], x: f64, y: f64, dy: f64) -> f64

```rust
/// 前缀序列求值。`dy` 在游戏里永远传 0。
```

### `L98–L115`

```rust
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
```

### `L117–L129` — const TOKEN_ARITY: [i32; 20] =

```rust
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
```

### `L133–L134` — const ADJUST_CONST_RANGE: f64 = 10.2

```rust
/// `adjust_tokens` 里常量 token 的取值系数：`.rodata` 槽 `0x19f758` 的 8 字节
/// `66 66 66 66 66 66 24 40` = `0x4024666666666666` = **`10.2`**（`mulsd` @ `0x4ee26e`）。**逐位**
```

### `L137` — trait FunctionRng

```rust
/// 线程 RNG 的输入边界。一次符号或类别抽样耗一个 u32，索引耗连续两个。
```

### `L144` — struct FunctionRandomizer

```rust
/// `0x4ee3a0` 经引用读取模式字节。`0x4ef020` 和 `0x4ee0e0` 按值接收。
```

### `L152–L153` — fn adjust_tokens(self, mut tokens: Vec<Token>, rng: &mut impl FunctionRng) -> Vec<Token>
- Scope: `impl FunctionRandomizer`

```rust
/// Linux `0x4ee0e0`。`0x4ee124` 在第一棵完整前缀树末尾直接跳到
/// `0x4ee320` 截断。只有读完整个向量后仍欠操作数才消费随机字。
```

### `L173` — fn create_random_region(self, rng: &mut impl FunctionRng) -> Vec<Token>
- Scope: `impl FunctionRandomizer`

```rust
/// Linux `0x4ef020`。长度按正态抽样后向零截断，负值产生空区域。
```

### `L179–L181` — fn create_random_function(&self, rng: &mut impl FunctionRng) -> MathFunction
- Scope: `impl FunctionRandomizer`

```rust
/// Windows RVA `0x307e0`，通过引用读取模式。三个阶段消费同一条字流。
/// Linux 缺槽分支 `0x51b90f / 0x51b923 / 0x51b95c` 也依次执行这三步。
/// 返回对象只有一个 Vec，外层采用 MathFunction 是按评分调用方推断的。
```

### `L219` — fn mutate_fine_tune(mut tokens: Vec<Token>, rng: &mut impl FunctionRng) -> Vec<Token>
- Scope: `impl FunctionRandomizer`

```rust
/// Linux `0x4ee720`。无可选叶子时原样返回，也不取索引。
```

### `L248–L249` — fn mutate_function(&self, tokens: Vec<Token>, rng: &mut impl FunctionRng) -> Vec<Token>
- Scope: `impl FunctionRandomizer`

```rust
/// Linux `0x4ee3a0`。`0x4ee44b` 先看符号位，微调臂直接返回。
/// 另一臂生成替换区域，再选半开区间，允许 start == end。
```

### `L258` — fn replace_region(self, mut tokens: Vec<Token>, rng: &mut impl FunctionRng) -> Vec<Token>
- Scope: `impl FunctionRandomizer`

```rust
/// `mutate_function` 的另一条分支。0x4ee50a 和 0x4ee533 各取一个 u64。
```

### `L278–L301`

```rust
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
```

### `L303` — struct MathFunction

```rust
/// 原版 `math_function::MathFunction`。转换器的 output 成为唯一的前缀向量。
```

### `L310–L311` — fn is_unary_tag(tag: Token) -> bool

```rust
/// 一元算子集合 = 二进制 `0x4ebc45 mov eax,0x1fe20` + `0x4ebc4a bt rax,rbp` 的**立即数位掩码**
/// （bit{5,9,10,11,12,13,14,15,16} = `NEG`/`SQRT`/`LOG`/`LN`/`EXP`/`ABS`/`SIN`/`COS`/`TAN`）。
```

### `L319–L323` — fn is_leaf_tag(tag: Token) -> bool

```rust
/// 叶子集合 = 二进制 `0x4ebc50 mov eax,0xe0007` + `0x4ebc55 bt rax,rbp` 的立即数位掩码
/// （bit{0,1,2,17,18,19} = `VAR_X`/`VAR_Y`/`VAR_DY`/`CONST`/`LEFT_BRACKET`/`RIGHT_BRACKET`）。
///
/// ⇒ 剩下的 tag 只有 5 个（`ADD`/`SUB`/`MUL`/`DIV`/`POW`）走二元臂，
/// 括号是**叶子**（不配对、不被剥掉），含变量不折。
```

### `L332` — fn new(text: String) -> Self
- Scope: `impl MathFunction`

```rust
/// Linux `0x4ed670`、Android `0x446c4c`。空向量在 `0x4edd0d` 跳过递归。
```

### `L338–L340` — fn create_regular_notation_tokens(text: String) -> Vec<Token>
- Scope: `impl MathFunction`

```rust
/// 四版 Mac 的 Map<Matches, _> 都保留本方法名。两个 2.0.60 切片在
/// 0x8f801 / 0xb8370 释放 Regex，然后才进入 reorder_recursive。
/// 将相邻词元改写归到本方法是根据临时对象寿命作的推断。
```

### `L344` — `impl MathFunction > fn create_regular_notation_tokens(text: String) -> Vec<Token>`

```rust
// Linux 0x4ed9f5 先收集整组切片。0x4eda69 逐个构造，0x4edae1 才过滤 tag 20。
```

### `L351` — `impl MathFunction > fn create_regular_notation_tokens(text: String) -> Vec<Token>`

```rust
// 0x4edb5f..0x4edb75，首位的减号单独处理。
```

### `L354` — `impl MathFunction > fn create_regular_notation_tokens(text: String) -> Vec<Token>`

```rust
// 0x4edde3 从原始数组读相邻两项。左边是 3..=16 或 18 时还缺操作数。
```

### `L359` — inline: `next = UNARY_MINUS;`

```rust
// 0x4ede28
```

### `L362` — `impl MathFunction > fn create_regular_notation_tokens(text: String) -> Vec<Token>`

```rust
// 0x4ede40..0x4ede69，左边 x/y/y'/常量/右括号，右边可开始一个项。
```

### `L394` — fn evaluate(&self, x: f64, y: f64, dy: f64) -> f64
- Scope: `impl MathFunction`

```rust
/// Windows RVA 0x2f4f0 到 0x2f507，先把游标置零，再求一棵子树。
```

### `L399` — fn simplify(&self) -> Self
- Scope: `impl MathFunction`

```rust
/// Windows RVA 0x2f520。返回新向量，不改原函数，忽略首棵树后面的词元。
```

### `L404–L406` — fn add_offset(&mut self, offset: f64)
- Scope: `impl MathFunction`

```rust
/// Windows RVA 0x2c920。先在开头插入 ADD，再追加常数。
/// 0x2c95f 和 0x2c983 之间可以再次扩容。输入不完整时，常数可能
/// 被原有子树消费，不能把常数与原树交换。
```

### `L412–L414` — fn evaluate_recursive(tokens: &[Token], i: &mut usize, x: f64, y: f64, dy: f64) -> f64
- Scope: `impl MathFunction`

```rust
/// Linux `0x4eb9d0`、Android `0x4452d4`。只消费从 `i` 开始的一棵前缀子树。
/// 越过结尾返回正零且不改游标。原版按 `0x1fe20` 与 `0xe0007` 分别判一元和叶子，
/// 其余先左后右。这里用切片借用原版 Vec 内容，避免热路径复制。
```

### `L428` — `impl MathFunction > fn evaluate_recursive(tokens: &[Token], i: &mut usize, x: f64, y: f64, dy: f64) -> f64`

```rust
// 0x4ebab7 使用带变量值的专用跳表。其余与常量折叠共用算子语义。
```

### `L437–L481` — fn remove_offset(&mut self)
- Scope: `impl MathFunction`

```rust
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
```

### `L483` — inline: `let mut len = self.tokens.len();`

```rust
// 4eb83b
```

### `L485` — `impl MathFunction > fn remove_offset(&mut self)`

```rust
// 4eb83f（首次）+ 4eb8e7（jne 回跳）
```

### `L486` — inline: `let first = self.tokens[0];`

```rust
// 4eb864
```

### `L488` — inline: `return;`

```rust
// 4eb868 add -3 / cmp 2 / jae
```

### `L490` — inline: `let mut n = 1usize;`

```rust
// 4eb870
```

### `L491` — inline: `Self::evaluate_recursive(&self.tokens, &mut n, 0.0, 0.0, 0.0);`

```rust
// 4eb878..4eb887（返回值丢弃）
```

### `L493` — inline: `return;`

```rust
// 4eb890..4eb897
```

### `L496` — inline: `return;`

```rust
// 4eb899（读的是 tag 的低 32 位）
```

### `L498` — inline: `self.tokens.pop();`

```rust
// 4eb8c0 + 4eb8c3：remove(len-1)
```

### `L499` — inline: `self.tokens.remove(0);`

```rust
// 4eb8cc..4eb8e3：remove(0)
```

### `L500` — inline: `len = self.tokens.len();`

```rust
// 4eb8db / 4eb8df / 4eb8e3：len -= 2
```

### `L504–L538` — fn evaluate_token(t: &Token, a: f64, b: f64) -> f64
- Scope: `impl MathFunction`

```rust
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
```

### `L557` — `impl MathFunction > fn evaluate_token(t: &Token, a: f64, b: f64) -> f64`

```rust
// 简化器跳过括号叶子。递归求值器直接收到括号时命中此分支。
```

### `L562–L626` — fn simplify_recursive(tokens: &Vec<Token>, i: &mut usize) -> Vec<Token>
- Scope: `impl MathFunction`

```rust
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
```

### `L629` — `impl MathFunction > fn simplify_recursive(tokens: &Vec<Token>, i: &mut usize) -> Vec<Token>`

```rust
// 0x4ebc13 jae：序列已耗尽 ⇒ 空 Vec（**不**消费）
```

### `L634` — inline: `*i += 1;`

```rust
// 0x4ebc3f inc rax + 0x4ebc42 mov [rdx],rax
```

### `L637` — `impl MathFunction > fn simplify_recursive(tokens: &Vec<Token>, i: &mut usize) -> Vec<Token>`

```rust
// 0x4ebcba call 0x4ebbe0
```

### `L640` — `impl MathFunction > fn simplify_recursive(tokens: &Vec<Token>, i: &mut usize) -> Vec<Token>`

```rust
// 0x4ebcd4 cmp dword [r14],0x11 ⇒ 跳表 0x1c3cb4 ⇒ 0x4ebfab 写回 CONST
```

### `L644` — `impl MathFunction > fn simplify_recursive(tokens: &Vec<Token>, i: &mut usize) -> Vec<Token>`

```rust
// 0x4ebd08..：push(op) 后 extend(子式)（子式**保留**）
```

### `L651` — `impl MathFunction > fn simplify_recursive(tokens: &Vec<Token>, i: &mut usize) -> Vec<Token>`

```rust
// 0x4ebc5f..0x4ebc96：叶子原样返回（len = 1）
```

### `L656` — `impl MathFunction > fn simplify_recursive(tokens: &Vec<Token>, i: &mut usize) -> Vec<Token>`

```rust
// 二元（ADD/SUB/MUL/DIV/POW）：0x4ebd87 左、0x4ebda2 右
```

### `L660` — `impl MathFunction > fn simplify_recursive(tokens: &Vec<Token>, i: &mut usize) -> Vec<Token>`

```rust
// 0x4ebde3 call 0x4eb920
```

### `L664` — `impl MathFunction > fn simplify_recursive(tokens: &Vec<Token>, i: &mut usize) -> Vec<Token>`

```rust
// 0x4ebe2d..0x4ebef0：push(op) + extend(左) + extend(右)
```

### `L698` — fn native_parser_stages_and_eval_positions()
- Scope: `mod parser_tests`

```rust
/// 同时校验片段、改写与选根，避免错误在最后一步相互抵消。
```

### `L754` — `mod parser_tests > fn native_parser_stages_and_eval_positions()`

```rust
// 单词构造不产生 tag 5。余下 19 种原始 tag 的全部有序对都有真值。
```

### `L766` — fn balanced_texts_are_unaffected()
- Scope: `mod parser_tests`

```rust
/// 括号**平衡**的文本：解析结果与"遇到 `)` 就收工"的老实现完全一样。
```

### `L776–L777` — fn unmatched_close_reduces_depth()
- Scope: `mod parser_tests`

```rust
/// 无主的 `)` 会降低右侧深度，后续词元照常参与选根（真解析器 `0x4ed670` 的实测值，
/// `docs/06-verification.md` (6-24)；13 条全集见 `tests/parse_stray_paren.rs`）。
```

### `L785` — `mod parser_tests > fn unmatched_close_reduces_depth()`

```rust
// 右括号之后仍可插入乘号（真解析器：`x)2 -> [MUL, VAR_X, CONST]`）
```

### `L791` — `mod parser_tests > fn unmatched_close_reduces_depth()`

```rust
// 负深度处的 `^` 作用在**整条式子**上（是整条子表达式结束，不是最近一个乘子结束）
```

### `L799–L800` — fn unbalanced_real_corpus_text_keeps_the_tail()
- Scope: `mod parser_tests`

```rust
/// 真语料里的那一例（`1782675382#0`）：老实现只解析出第一项（12 个 token），
/// 真解析器给 27 个 token 的 `SUB(ADD(…), CONST)`。
```

### `L812–L816` — fn func_chain_before_minus_is_dropped()
- Scope: `mod parser_tests`

```rust
/// **函数链后面紧跟 `-`：整条链被丢掉，`-` 当一元负号**（`docs/03` §3）。
///
/// 每条都是真二进制 `0x4ed670` 的直调观测（`tools/parse_matrix.py`，同一批也钉在
/// `fixtures/parse_matrix_truth.tsv`）。旧实现把函数当成"缺操作数的节点"留着，
/// 于是 `sin-x` 给 `SUB(SIN, X)` —— 那是错的。
```

### `L819` — inline: `assert_eq!(tags("sin-x"), vec![5, 0]);`

```rust
// NEG, VAR_X
```

### `L820` — inline: `assert_eq!(tags("sin-x^2"), vec![5, 8, 0, 17]);`

```rust
// NEG, POW, X, 2（负号比 ^ 松）
```

### `L821` — inline: `assert_eq!(tags("logtan-.5"), vec![5, 17]);`

```rust
// 链上 log/tan 一起丢
```

### `L822` — inline: `assert_eq!(tags("2sin-3"), vec![6, 17, 5, 17]);`

```rust
// MUL, 2, NEG, 3
```

### `L823` — inline: `assert_eq!(tags("sin-sin"), vec![5, 14]);`

```rust
// 右边的 sin 没操作数、照样留
```

### `L825` — `mod parser_tests > fn func_chain_before_minus_is_dropped()`

```rust
// 两个幂同级。右侧幂当根，左段中的负号只消费 x。
```

### `L827` — `mod parser_tests > fn func_chain_before_minus_is_dropped()`

```rust
// `+` `*` `^` 不触发丢弃
```

### `L835–L838` — fn missing_left_operand_of_minus_is_zero()
- Scope: `mod parser_tests`

```rust
/// **`+` / `-` 缺左操作数都补 `CONST 0`**；一元负号**只**在操作数位置产生。
///
/// 旧实现在 `expr()` 里把"左缺的 `-`"翻成一元负号，于是 `)-1e3` 给 `NEG(...)`；
/// 真二进制是 `SUB(CONST 0, ...)`（真值同 `fixtures/parse_matrix_truth.tsv`）。
```

### `L843` — inline: `assert_eq!(tags("x)+"), vec![3, 0, 17]);`

```rust
// `+` 那条不变
```

### `L846–L850` — fn lowercasing_is_ascii_only()
- Scope: `mod parser_tests`

```rust
/// **小写化只折叠 ASCII 大写**（真解析器 `0x4ed7a3`–`0x4ed7ba`），
/// 不是 Rust 的 `str::to_lowercase()`（全 Unicode）。
///
/// 唯一可观测差别是 `Π`（U+03A0）：Unicode 折叠会把它变成 `π` → `n` → CONST π；
/// 真解析器不动它 ⇒ 未匹配字符、被跳过。`π` 本身两条路一样（都是 CONST π）。
```

### `L853` — inline: `assert_eq!(tags("\u{03a0}"), Vec::<u32>::new());`

```rust
// 空 token 串
```

### `L857` — inline: `assert_eq!(tags("PI"), vec![17]);`

```rust
// ASCII 折照旧
```

### `L912` — `mod denom_randomizer_tests > fn arity_table_is_the_rodata_array()`

```rust
// `.rodata 0x1c47d0` 80 字节 = 20 个 int32，本轮实读
```

### `L914` — inline: `assert_eq!(&TOKEN_ARITY[..3], &[-1, -1, -1]);`

```rust
// VarX/VarY/VarDy
```

### `L915` — inline: `assert_eq!(&TOKEN_ARITY[3..9], &[1, 1, 0, 1, 1, 1]);`

```rust
// Add..Pow（UnaryMinus=0）
```

### `L916` — inline: `assert_eq!(&TOKEN_ARITY[17..], &[-1, -1, -1]);`

```rust
// Const / L / R 括号
```

### `L917` — inline: `assert_eq!(ADJUST_CONST_RANGE.to_bits(), 0x4024_6666_6666_6666);`

```rust
// 10.2
```

### `L918` — `mod denom_randomizer_tests > fn arity_table_is_the_rodata_array()`

```rust
// 完整前缀表达式 Σ = -1 ⇒ 一个都不补
```

### `L923` — `mod denom_randomizer_tests > fn arity_table_is_the_rodata_array()`

```rust
// 缺操作数：单个二元算子 ⇒ Σ = +1 ⇒ 补 2 个
```

### `L959` — fn c(v: f64) -> Token
- Scope: `mod remove_offset_tests`

```rust
/// 快捷构造：`c(3.0)` = `CONST 3`。
```

### `L964–L965` — fn run(tokens: Vec<Token>) -> Vec<Token>
- Scope: `mod remove_offset_tests`

```rust
/// 真值的**来源**：`docs/06-verification.md` (6-125.4b) 用 unicorn 直调 `0x4eb830` 得到的输入输出表
/// （T79，逐位）；下面每条都逐行对应那张表，**不是**我跑我方实现抄回来的输出。
```

### `L976` — fn strips_outer_add_or_sub_const()
- Scope: `mod remove_offset_tests`

```rust
/// 表 1–2：最外层 `± CONST` 被剥掉（`4eb868` 的 {3,4} 两支都走同一条路）。
```

### `L992` — fn strips_repeatedly()
- Scope: `mod remove_offset_tests`

```rust
/// 表 3：**连剥两层**（`4eb8e7 jne` 回跳那一轮）。
```

### `L1005` — fn keeps_middle_expression_intact()
- Scope: `mod remove_offset_tests`

```rust
/// 表 4：中间的表达式**整棵**保留（一元 `sin` 那个子树不动）。
```

### `L1021` — fn keeps_middle_constant()
- Scope: `mod remove_offset_tests`

```rust
/// 表 5：中间是**一个常量**也算"完整表达式"（`n == len-1` 成立）。
```

### `L1029` — fn leaves_non_matching_sequences_alone()
- Scope: `mod remove_offset_tests`

```rust
/// 表 6–8：四条"剥不动"的路（首 token 不是 ±、或 n != len-1）。
```

### `L1062` — fn strips_two_layers_through_composite_middle()
- Scope: `mod remove_offset_tests`

```rust
/// 表 10 / 12：中间是**复合表达式**时的两层剥离。
```

### `L1082` — fn empty_is_noop()
- Scope: `mod remove_offset_tests`

```rust
/// 空表：`4eb83f test rbx,rbx ; je` ⇒ 立刻返回。
```

### `L1088` — fn parse_then_remove_offset()
- Scope: `mod remove_offset_tests`

```rust
/// 端到端：`x+3` 剥成 `x`（`parse` 给的 token 流形状见 `parser_tests::balanced_texts_are_unaffected`）。
```

### `L1104–L1105` — const TRUTH: &str = include_str!("../fixtures/windows_simplify_truth.tsv")
- Scope: `mod simplify_tests`

```rust
// Both tables share their inputs. H14 exercises argument reduction for sin(1e300).
// Linux 0x4ebbe0 and Windows x64 RVA 0x2ce80 return different constant bits.
```

### `L1138` — fn parse_tokens(s: &str) -> Vec<Token>
- Scope: `mod simplify_tests`

```rust
/// `3:0x4008000000000000,17:0x…` → `Vec<Token>`
```

### `L1162` — fn simplify_recursive_matches_the_platform_fixture_bit_for_bit()
- Scope: `mod simplify_tests`

```rust
/// **主判据**：104 条输入集，token 流 + 常量位型 + 消费计数逐位相同。
```

### `L1203–L1205` — fn the_truth_table_is_input_sensitive()
- Scope: `mod simplify_tests`

```rust
/// **反面对照（判据非空）**：把 B03 的 `CONST(3)` 改 1 ulp，我方输出必须**不再**等于真值。
///
/// 证明上面那条测试不是在"两边都读同一份夹具"里自证：它真的对输入敏感。
```

### `L1239` — fn operator_sets_are_the_two_immediates_from_the_machine_code()
- Scope: `mod simplify_tests`

```rust
/// 两个集合的**位掩码立即数**与机器码逐位相同（`0x4ebc45` / `0x4ebc50`）。
```

### `L1259` — `mod simplify_tests > fn operator_sets_are_the_two_immediates_from_the_machine_code()`

```rust
// 剩下的必须是 5 个二元算子（没有第 20 种可能）
```

### `L1268–L1269` — fn evaluate_token_arms_match_the_rodata_jump_table()
- Scope: `mod simplify_tests`

```rust
/// `evaluate_token`（`0x4eb920`）的 18 个臂：只钉**能逐位钉住**的那几条，
/// 其余（libm 臂）由主测试的 `.tsv` 覆盖。
```

### `L1281` — `mod simplify_tests > fn evaluate_token_arms_match_the_rodata_jump_table()`

```rust
// `Const` 臂读**该 token 自己的** value（`0x4eb96f movsd xmm0,[rdi+8]`）
```

### `L1283` — `mod simplify_tests > fn evaluate_token_arms_match_the_rodata_jump_table()`

```rust
// `VAR_*` 臂返回 0.0（`0x4eb939 xorps xmm0,xmm0`）
```

### `L1287` — `mod simplify_tests > fn evaluate_token_arms_match_the_rodata_jump_table()`

```rust
// `Div` 是裸 `divsd`：`0/0` 给**负 NaN**、`1/0` 给 `+inf`
```

### `L1290` — `mod simplify_tests > fn evaluate_token_arms_match_the_rodata_jump_table()`

```rust
// `Pow` 走 libm `pow`：`(-0.0)^-1 = -inf`（python `**` 会给 +inf ⇒ 预注册 §1.4）
```

### `L1294–L1299` — fn parser_and_evaluator_do_not_fold_but_agree_in_value()
- Scope: `mod simplify_tests`

```rust
/// **生态结论（代码侧的一半）**：解析器不折、求值器不折，折叠只是**另一个函数**。
///
/// 真二进制的调用图（`addr_probe.py callers 0x4ebbe0` = 7 条 `call rel32`，全在函数进化器
/// `0x51b440` / `0x51d080` 与本函数自身里）⇒ 玩家输入的 `2*3+1` 在解析后**仍是 5 个 token**。
/// 这条测试钉住的是：我方 `parse` 的产物**不是**折叠后的产物，
/// 而 `eval` 直接吃解析产物、结果与折叠后求值相同（折叠不改数值）。
```

### `L1313–L1315` — `mod simplify_tests > fn parser_and_evaluator_do_not_fold_but_agree_in_value()`

```rust
// 折叠不改数值 ⇒ 两条路径的值必须逐位相同（这也是"它不该进玩家求值路径"的
// 语义依据：接不接它，玩家看到的值都一样，接了只会把 AI 专用的中间结构写进
// 玩家的函数文本）
```

### `L1323` — fn decimal_arithmetic_would_get_these_wrong()
- Scope: `mod simplify_tests`

```rust
/// 三条"十进制反推会错"的活例子（`docs/06-verification.md` (6-156.3) 的教训）。
```

### `L1326` — `mod simplify_tests > fn decimal_arithmetic_would_get_these_wrong()`

```rust
// exp(ln 7) 差 **1 ulp**：真值 6.999999999999999，不是 7.0
```

### `L1335` — `mod simplify_tests > fn decimal_arithmetic_would_get_these_wrong()`

```rust
// (1+1)^(2*2) = 16，不是 2^2
```

### `L1351` — `mod simplify_tests > fn decimal_arithmetic_would_get_these_wrong()`

```rust
// sqrt(-1) 是 `sqrtsd` 给的**负** NaN
```

### `L1360` — fn partial_fold_keeps_the_simplified_subtree()
- Scope: `mod simplify_tests`

```rust
/// 部分折叠：外层不可折时，**子式已经被折过了**（`E07` 直证；`I04` 是空右操作数）。
```

### `L1378` — `mod simplify_tests > fn partial_fold_keeps_the_simplified_subtree()`

```rust
// I04：`[ADD, [ADD,1,2]]` ⇒ 左子式折成 C(3)、右子式是空流 ⇒ 外层不折
```

### `L1479` — `mod randomizer_region_tests > fn mutate_function_splices_a_random_region_when_short()`

```rust
// [+, 1, x] 在 [1,1) 插入 x 后只保留第一棵完整表达式。
```
