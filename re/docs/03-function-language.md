# 03 · 函数语言与输入框处理

输入框把文本交给 `MathFunction::new`。本页区分玩家输入、单个片段和已经构造好的前缀序列。三个入口接受的内容不同。

- **解析与求值**由 `src/math_function.rs` 调用 `src/function_token.rs` 和 `src/polish_notation_converter.rs`。Linux 原版入口为解析 `0x4ed670`、递归求值 `0x4eb9d0`、去偏移 `0x4eb830`、简化 `0x4ebbe0` 和转文本 `0x4ec160`。
- **输入框**见 `src/graphwar_function_input.rs`，屏幕键盘接线见 `src/function_button_manager.rs`。

## 1. Token 内存表示

〔逐位〕`FunctionToken` 的 20 个变体每个占 16 B。头 8 B 是判别值，只有 `CONST(f64)` 使用 `+8` 的载荷。对其他变体，夹具中的零是导出约定，不能读取未初始化的尾部。`FunctionToken::new` 构造失败时的 20 属于 `Option`。〔推断〕复原时用 `repr(u64)` 固定这组布局，原作者是否声明了该属性未知。数值标签 `Function` 和 `Token::from_parts` 留给离线工具，定义见 `re/scaffold/token.rs`。

| tag | 记号 | tag | 记号 | tag | 记号 |
|---:|---|---:|---|---:|---|
| 0 | `x` | 7 | `/` | 14 | `sin` |
| 1 | `y` | 8 | `^` | 15 | `cos` |
| 2 | `y'` | 9 | `sqrt` | 16 | `tan` |
| 3 | `+` | 10 | `log`（以 10 为底） | 17 | `const` |
| 4 | `-` | 11 | `ln` | 18 | `(`（不进入求值） |
| 5 | `neg`（一元负） | 12 | `exp` | 19 | `)`（不进入求值） |
| 6 | `*` | 13 | `abs` | | |

## 2. 预处理与分词（`0x4ed670`）

〔观测〕原版按以下顺序处理字符串。四版 Mac 的迭代器类型保留了父方法名 `MathFunction::create_regular_notation_tokens`。它内联在构造函数中，Linux 的步骤与实测范围见[分词入口核验](06-verification.md#82-分词入口与迭代器寿命)。

1. **ASCII 小写化**：逐字节将 `'A'..='Z'` 转为小写（`0x4ed7a3`–`0x4ed7ba`），**不做全 Unicode 折叠**（因此大写 `Π` U+03A0 不会变成 `π`，会被直接忽略）。
2. **π 替换**：依次执行 `replace("pi", "n")` 与 `replace("π", "n")`（`0x4ed7ce`、`0x4ed831`），因此 `n` 是圆周率 π 的别名。〔观测〕每次替换都释放旧分配，再把新缓冲写回输入槽。见[验证 §513](06-verification.md#513-分词替换和前缀选根)。
3. **固定正则分词**（`.rodata 0x1c4347`，长 77 字节）：
   ```regex
   [0-9]*\.?[0-9]+|\(|\)|x|y'|y|\+|-|\*|/|\^|sqrt|log|abs|sin|cos|tan|ln|n|exp|e
   ```
   其中 `y'` 排在 `y` 之前，未匹配字符直接跳过。Linux 在 `0x4ed9f5` 收集所有匹配片段，形成 `Vec<&str>`，迭代器释放后才逐个解析。

4. `FunctionToken::new` 在 Linux 经 `0x4eda69 → [0x9bac20] → 0x47fd60` 调用，Android 为 `0x446ed8 → 0x3c0da0`。先试浮点数，再按片段字节数分派。未识别片段返回 tag 20，`0x4edae1` 过滤它。内置常量 `e` 为 `0x4005bf0a8b145769`，`n` 为 `0x400921fb54442d18`。直接传片段 `pi` 也能得到同一个 π。**[逐位]** 双平台的 42 组片段对照见 `fixtures/math_function_truth.jsonl`。

| 输入 | 直接调用片段构造函数 | 作为整条公式的解析结果 |
|---|---|---|
| `1e-2` | 常量 0.01 | `(1 * e) - 2` |
| `π` | 未识别，tag 20 | 预处理后为 `n`，得到 π |
| `ˆ`（U+02C6） | 幂，tag 8 | 正则跳过该字符，`2ˆ3` 得 `2 * 3` |
| `-` | 二元减，tag 4 | 首位改为一元负号，tag 5 |

## 3. 从相邻词元到前缀序列

〔观测〕分词时先保留整组匹配片段，再另建候选和筛后词元向量。三个 Linux 版本的[释放顺序和空项试验](06-verification.md#892-正则片段在什么时候释放)可区分复用与借用片段的写法。

**[观测]** `MathFunction::new` 在构造整组词元并过滤失败项后线性扫描。首个 `-` 在 `0x4edb75` 改为一元负号。后续规则在 `0x4edde3` 读取原始相邻两项，按左邻分类。

| 左邻 | 右邻 | 中缀向量的变化 |
|---|---|---|
| 运算符或函数（tag 3 至 16）、左括号 | `-` | `0x4ede28` 写 tag 5 |
| `x`、`y`、`y'`、常量、右括号 | 满足 `0x7fe27` 位掩码 | `0x4ede69` 在右邻之前写乘号 |
| 其他组合 | 任意 | 保留原词元 |

掩码命中变量、常量、一元函数和左括号，还包含原始分词不会单独产生的 tag 5。**[逐位]** 两个平台在每次片段构造前后及转换器入口截获的 19 × 19 种可达原始相邻组合均一致。`2(x)y` 送给转换器的序列为 `2 * ( x ) * y`。空向量跳过转换。〔推断〕扫描结束后才释放正则对象，因此复原时把相邻改写放在 `create_regular_notation_tokens` 内。原版内联前的准确返回类型未知。

### 3.1 选根与结合性

〔观测〕Windows 在 `0x546c0` 保留 `PolishNotationConverter::to_polish_notation`。入参已完成相邻词元改写。它接收中缀向量，空输入跳过递归，最后释放输入分配并返回前缀向量。`MathFunction::new` 自己在 `0x2f18e` 直接调用同一递归体 `0x543c0`。两种输入容量的原版执行见[验证 §119](06-verification.md#119-随机候选与中缀转换)。

**[观测]** Linux `0x4edd1f → 0x4f5450`，Android `0x4471b4 → 0x44db78`。`PolishNotationConverter::reorder_recursive` 扫描闭区间。左括号加一层，右括号减一层。括号只改深度。先取**有符号深度最小**的一层，再取该层表值最大的词元作根。表 `0x1c4838` 中左右括号同为 1、原子为 2、函数为 3、幂和一元负号同为 4、乘除为 6、加减为 7。平级仅在二者都是二元运算时改取右边。输出根后，二元根先左再右，一元根只取右段，叶子结束。

〔观测〕扫描阶段保留候选下标与引用。写入根词元之后再读一次原槽标签来区分叶子、一元与二元。二元根缺左支时是否补零仍取决于写入前的值。原版下标检查对应源文件 `116:55` 与 `36:52`，独立干预与 174 式对照见[验证 §513](06-verification.md#513-分词替换和前缀选根)。

**[逐位]** Windows 2.0.60 中 `FunctionToken::precedes` 在 RVA `0x4a330` 对两项的表值执行无符号严格小于。全部 400 种有序组合中，152 种返回真。相同优先级时比较函数两个方向都返回假。两个二元运算符同级时，转换器用 `!new.precedes(best)` 让后到的词元成为根。Linux `0x1c4838` 和 Android `0x19e18c` 都有 20 项。紧随其后的 `0x1c4888`、`0x19e1dc` 只重复了前 18 项。

**[逐位]** 以下中缀和前缀来自双平台同一条公式的分阶段对照。

| 原文 | 转换器看到的中缀 | 前缀序列 | 影响 |
|---|---|---|---|
| `2^3^2` | `2 ^ 3 ^ 2` | `^ ^ 2 3 2` | 右边的幂作根，算得 64 |
| `-x^2` | `neg x ^ 2` | `neg ^ x 2` | 同级保留先出现的一元根，得到 `-(x^2)` |
| `x^-y` | `x ^ neg y` | `^ x neg y` | 先出现的幂保留，指数为 `-y` |
| `sin-x` | `sin neg x` | `neg x` | 一元负号的表值更大。取根时左侧的 sin 被舍去 |
| `sin(-x)` | `sin ( neg x )` | `sin neg x` | 外层 sin 先当根，内层再取负号 |
| `x+2)3` | `x + 2 ) * 3` | `* + x 2 3` | 乘号的深度为 −1，结果为 `(x+2)*3` |

### 3.2 缺操作数与求值游标

**[观测]** 只有二元加减在左右子段没有输出时各补一个 `CONST(+0.0)`（`0x4f56f7`、`0x4f575f`）。其他运算符保持缺口。`MathFunction::evaluate_recursive`（`0x4eb9d0` / `0x4452d4`）共用一个游标，读到词元先自增，再取所需个数的参数。游标已经达到或越过序列长度时返回正零且不移动。直接喂入括号会在读走该词元后走错误分支。正常解析生成的前缀不含括号。

**[逐位]** `+` 产生 `+ 0 0`，`*` 只产生 `*`。`sin^2(x)` 的前缀为 `* ^ sin 2 x`，求值时 sin 先读走 2，幂再读走 x，乘法的右侧读到末尾才得到零。在 `x=3` 时输出正零。`x+)3` 的前缀为 `* + x 0 3`，加法的空右段已显式补零。

`MathFunction::new` 返回前缀序列，`2^3^2` 中的两个幂仍在。**[观测]** AI 的常量折叠入口为 `0x4ebbe0`。**[逐位]** 单词元求值 `0x4eb920` 与递归求值的括号分支均以 `src/math_function.rs:184:24` 报错，打印 `Invalid token LEFT_BRACKET` 或 `Invalid token RIGHT_BRACKET`，见 [验证 §40](06-verification.md)。〔观测〕早期 Windows 的单词元入口接收三个坐标和两个操作数，目标版五个架构的独立入口在抽样时只用于二元折叠。〔推断〕两处算子逻辑共用源码，部分调用经内联消失。复原端 Windows GNU 仍保留额外调用，详见[验证 §514](06-verification.md#514-递归求值器和单词元调用)。〔未知〕原始内联属性、借用写法和局部变量名。

## 4. 对数与幂的定义域行为（`0x4eb9d0`）

求值器对 `log`、`ln`、`pow` 直接通过 GOT 槽调用系统 `libm`（`log10` `0x9bc270`、`log` `0x9bbec0`、`pow`），**不存在额外定义域检查**（逐位）：

| 输入 | `log`（`log10`） | `ln`（`log`） |
|---|---|---|
| `0.0` / `-0.0` | `-inf`（`0xfff0000000000000`） | `-inf` |
| `1e-320`（次正规数） | `-320.000004834948` | `-736.8272408909739` |
| 负数（如 `-1.0`） | `NaN` | `NaN` |

〔逐位〕弦长是 `NaN` 或 `+inf` 时，采样器可以缩小上界继续二分。例如 `sqrt(0.004-x)` 第一次试探无定义，第二次仍能接受新点。普通模式还会重查半步。终止条件与具体参数见 [采样 §4](04-path-sampling.md)。

> **Steam 运行时输入可达性（观测）**：Steam Linux Runtime 默认设置 `LC_ALL=C`，会破坏 X11 dead-key 组合导致玩家无法直接敲出 `^`。官方启动脚本 `start_graphwar.sh` 通过 `unset LC_ALL; export LC_CTYPE=C.UTF-8` 规避该问题。

## 5. Token 转文本（`0x4ec160`）

〔逐位〕`MathFunction::to_string_recursive(&self, pos: &mut usize) -> String` 从游标读一棵子树。跳转表在 `0x1c3cfc`，共 18 项。每层递归独立返回一个字符串，父层在自己的字符串中追加子串。两平台共用的 1,049 个输入中，5,065 次正常子树返回的起止游标、容量与文本逐项记录在 `fixtures/function_string_truth.jsonl`。另有 4 次调用读到括号，游标先前进再进入 `src/math_function.rs:285:28` 的报错分支。离线的 `try_to_text` 在调用前检查当前子树，遇到括号返回 `None`。

- **无空格**：输出不插入任何空格，如 `(-1.06*x)`、`tan(sin((-0.12*x)))`。
- **括号规则**：每个二元运算符一律包一层括号（如 `(x+1.00)`、`sqrt((x+1.00))`）；一元负号 `neg` 不加括号（`-x`、`-(x^2.00)`）。
- **常量精度**：借用原词元里的浮点值，按 Rust `format!("{value:.2}")` 保留两位小数（无科学计数法、无 `pi`/`e` 还原、保留 `-0.00`）。〔观测〕回调收到的常量地址和干预对照见[验证 §515](06-verification.md#515-常量折叠的输出槽与打印时借用的值)。
- **越界缺子式**：写出空串，如 `[ADD, VAR_X]` → `(x+)`；每次调用只消费一棵子树。
- **往返特性**：在 `fixtures/to_text_roundtrip.tsv`（1,040 例）上与二进制 1,040/1,040 逐字符一致；963/1,040 为不动点。不闭合情形来自三类原生行为：① 负常量作为 `^` 左底座（`(-2.50^y)` 再解析变为 `-(2.50^y)`）；② 缺操作数空位被补 `0`；③ `NaN`/`inf` 文本被当作变量 `n` 等重新分词。另外 `FunctionInfo.corrected_function` 中的 ` + c`（3 位小数）由开火修正拼接，不经 `to_text`。

### 5.1 零下标入口与偏移

〔逐位〕化简样本 H14 的 `sin(1e300)` 在本机 Linux 返回 `bfea2c16b010e385`，在历史 Windows 记录、Windows 11 客体和本机 Wine 的 `0x027f` 下返回 `bfe52ec076f4df9b`。另有三个样本在原版与探针之间只差非 `CONST` 词元第二个字的内容。化简测试逐项比较游标、判别值和所有常数位型，完整缓冲区另报，见[验证 §120](06-verification.md#120-windows-函数与回放点列)。 Windows 11 切换到 `0x037f` 后的 H14 与历史记录不再一致，见[验证 §137](06-verification.md#137-windows-11-与-wine-的同机数值对照)。

〔观测〕Windows COFF 单独保留 `MathFunction::evaluate`、`simplify`、`to_string`。这三个入口都在栈上创建初值为零的游标，分别调用对应的递归函数。化简返回新序列，只消费第一棵子树。〔推断〕复原时用 `MathFunction` 承接化简结果，原版源码是否另有同布局的返回类型未知。

〔逐位〕`GraphwarShotCalculator::calculate_function_offset` 求 `y₀ − f(±x₀, 0, 0)`，只在翻转时对 `x₀` 取反。`MathFunction::add_offset` 原地在开头插入 `ADD`，再把 `CONST(c)` 追加到末尾。普通模式的电脑评分直接使用这个全精度序列。实战提交另走 [修正文本](guide/02-函数与弹道.md#7-修正常数-c普通模式) 流程，先打印三位小数，再重新解析。

用不完整的前缀 `[MULTIPLY, VAR_X]` 就能看出顺序的影响。追加 `3.125` 后序列为 `[ADD, MULTIPLY, VAR_X, CONST(3.125)]`。乘法已经消耗常数，最外加法缺少右项。`x = 2` 时求值得 `6.25`，转文本得到 `((x*3.12)+)`。此时 `remove_offset` 找不到独立的右侧常数，保留原序列。入口和复跑见 [验证 §41](06-verification.md)。

## 6. 输入框行为（`graphwar_function_input.rs`）

输入框有三个独立的入口。物理键盘、屏幕键盘和提交信号使用不同的处理路径。

1. **物理键盘** [观测]。`0x4fedc0` 只接管按下且非重复的 `InputEventKey`。键帽是 `^` 且 Unicode 为零时插入 `^`。另有 43 个 Unicode 值会一次插入两个字符，首字符固定为 `^`，第二字符来自下表。普通 ASCII、无效码位以及表外字符交还引擎。
2. **刷新与提交** [观测]。`force_update_cb` 在 `0x4f231c` 先将原文交给更新回调。`0x3a5570` 写入后端 `+0xe0` 的 String。`0x4f28dc` 的去空格发生在后面。回车回调 `0x4f4275` 只发出 `fire`，后端从缓存取文本，输入框随后重新取得焦点。
3. **屏幕键盘** [观测]。左移与退格匹配光标前的函数名前缀，右移与向右删除匹配光标后的函数片段。按 5、4、3、2 个字符依次试，未命中再按单字符处理。`0x4f4410` 每次只排入一个字符的延迟退格。完整匹配表、末尾边界与命令例外见 [客户端](16-client.md) §32.2。
4. **字号自适应与信号**：Windows COFF 符号 RVA `0x35b00`（`update_sizes`）证实字号按视口宽整数除 30、文本宽度按 `UTF-8 字节数 × 0.55f32` 估算超宽缩小；`ready` 连接根 Window 的 `size_changed` 与自身的 `text_changed`、`text_submitted`。

### 6.1 物理按键的转换

〔观测〕表中每行两列按位置一一对应。例如 `²` 插入 `^2`，`Â` 保留大小写并插入 `^A`，`⁽` 插入 `^(`。这一步只在按键事件发生时执行。直接提交带有这些码位的文本时，分词行为见 §2。

| 输入事件的 Unicode | `^` 后面的字符 | Linux ELF |
|---|---|---|
| `²³·¹` | `23.1` | `0x1c3d5c` |
| `ÂÊÎÔÛâêîôû` | `AEIOUaeiou` | `0x1c3d5c` |
| `ĈĉĜĝĤĥĴĵŜŝŴŵŶŷ` | `CcGgHhJjSsWwYy` | `0x1c3d5c` |
| `⁰⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾` | `0456789+-=()` | `0x1c4074` |
| `˙Ẑẑ` | `.Zz` | `0x4ff08b`、`0x4ff06b`、`0x4ff076` |

〔观测〕第一张表覆盖 `U+00B2..U+0177` 的 198 个槽，第二张覆盖 `U+2070..U+207E` 的 15 个槽。两表分别有 28 和 12 个非默认分支。另有三处直接比较。按键不保证表达式合法，例如 `⁼` 会插入 `^=`。机码与真场景复跑见 [验收方法](06-verification.md) §19。

## 7. 离线差分验证

解析器与求值器差分矩阵（`fixtures/parse_matrix.jsonl` 7,106 条构造式 + 16,821 条真语料去重原文，`fixtures/parse_matrix_truth.tsv`）结果：
- token 序列：`7,106 / 7,106` 与 `16,821 / 16,821` 全部一致；
- **[逐位]** 在 Linux x86-64 本机 CPU 直接执行原版 ELF。矩阵求值 `49,742 / 49,742`，真实回放 `117,747 / 117,747`，包括所有 NaN 与有符号零。仅用 Unicorn 跑同一 ELF 时，矩阵求值 `49,735 / 49,742`，差异见 §7.2。

复跑命令（离线，无需 unicorn）：

```bash
$PWD/.reference/venv/bin/python re/tools/parse_matrix.py --ours
$PWD/.reference/venv/bin/python re/tools/parse_matrix.py --check-truth
```

### 7.1 重放原版调用链

`re/tools/math_function_oracle.py` 校验两份 ELF 的哈希，再比较 77 字节正则、42 个独立片段、81 条公式和 26 组游标。**[逐位]** 比较 tag 与常量的全部 64 位。非恒定词元的未初始化载荷不计入。错误输入在 Linux `0x4ebbda`、Android `0x445528` 的 panic 调用前停止，只核对到达的分支与游标 **[观测]**。

```bash
.reference/venv/bin/python re/tools/math_function_oracle.py --check
cargo test --offline --lib native_parser_stages_and_eval_positions
.reference/venv/bin/python re/tools/parse_matrix.py --run --jobs 12
.reference/venv/bin/python re/tools/parse_matrix.py --check-original
.reference/venv/bin/python re/tools/parse_matrix.py --ours --check-truth
.reference/venv/bin/python re/tools/parse_matrix.py --real-all --jobs 16
```

矩阵真值可从 `--run` 的原版输出重新生成并对比 `fixtures/parse_matrix_truth.tsv`。真实回放通过 `--real-all` 单独读取，未混入构造矩阵。

### 7.2 本机 CPU、原版导入的数学库与模拟器

`re/tools/math_function_native.py` 校验 ELF 的 SHA-256，从导出符号 `gdext_rust_init` 确定基址。用原版分配器构造字符串，直接调用 `0x4ed670` 和 `0x4eb9d0`，最后用原版释放入口回收向量。比较两套程序从同一原文独立得到的词元、常量和每个求值结果的 64 位。原版的非恒定词元只比较 tag。无需运行 Godot。

**[观测]** 原版 ELF 导入 `log`、`exp` 和 `pow` 的版本都是 `GLIBC_2.2.5`。本机编译器默认导入 `GLIBC_2.29`。`compat/math/elf_math.rs` 在 Linux x86-64 glibc 上选择原版符号版本，模拟器通过 `dlvsym` 解析同一组入口。Windows x64 由 `compat/math/windows_math.rs` 匹配发行版的 x87 内核与系统 MSVCRT 入口，详见[同机对照](06-verification.md#137-windows-11-与-wine-的同机数值对照)。标量链接与角度调用的独立对照见[验证 §360](06-verification.md#360-windows-玩家库的数学调用)和[验证 §361](06-verification.md#361-linux-数学库的链接与装载)。AMD 与 Intel 之间的舍入差异见[验证 §359](06-verification.md#359-两台处理器的-x87-舍入)。其余平台沿用各自的数学库，直接调用 `f64` 关联函数。移除冗余转发的核对见[验证 §575](06-verification.md#575-哪些平台需要数学转发)。Android 的跨架构控制组共用宿主数学库，另有[一份 ARM64 数学库的独立对照](19-android.md#44-waydroid-的-arm64-数学库样本)。结果只适用于这份样本。

〔观测〕在同一 Rust 1.96.0 构建中改用普通数学调用，链接目标从 glibc 2.28 改为 2.29 时，双精度导入随之改变。见[验证 §518](06-verification.md#518-linux-数学调用的链接目标)。保留适配时，采样和求值绑定的版本也可能不同，见[验证 §519](06-verification.md#519-求值与采样分别绑定的数学符号)。

**[逐位]** 在本机 glibc 2.44，`ln(-2.5)` 对应的 `log@GLIBC_2.2.5` 返回 `7ff8000000000000`，默认入口返回 `fff8000000000000`。修正前，原版 CPU 与重建程序在构造矩阵有 108 条公式共 177 个差异，冻结语料有 43 条共 135 个差异，全部只差 NaN 符号位且含 `ln`。用原版重新生成的单项夹具中，`eval.tsv` 的 `ln(-2)` 与 `simplify_truth.tsv` 的 H09 同样发生符号翻转。另把一元负号样本的旧标签 `abs` 改为 `neg`，输入 tag 仍为 5。

**[逐位]** 链接修正后，Unicorn 和原版 CPU 仍在矩阵 id 2517 的自变量组 6、id 4372 的组 0 至 5 有差异（组号从零开始）。两边分别为正、负 quiet NaN。`--check-truth` 仅接受这七个位置的这一对位串并单独报告。直接本机对照没有任何豁免。见 [CONFLICTS.md](CONFLICTS.md) C-12。

```bash
objdump -T .reference/upstream/libgraphwarrust.so | grep -E ' (log|exp|pow)$'
.reference/venv/bin/python re/tools/math_function_native.py --check
.reference/venv/bin/python re/tools/gen_fixtures.py --check
.reference/venv/bin/python re/tools/simplify_truth.py --check
```
