# [graphwar_root_node](graphwar_root_node.md) · Part 2

### `L5500` — fn forwarding_agrees_with_the_module_decision_table()
- Scope: `mod node_class > mod tests`

```rust
/// 切屏决策表：本类转发过去的就是这条式子（用模块的纯函数对一遍）。
```

### `L5503` — `mod node_class > mod tests > fn forwarding_agrees_with_the_module_decision_table()`

```rust
// 命中非 PlayScreen ⇒ Show（可见性 true）
```

### `L5509` — `mod node_class > mod tests > fn forwarding_agrees_with_the_module_decision_table()`

```rust
// PlayScreen 命中 + ads_slot + 原先不可见（隐藏 → 可见）⇒ 先 destroy_ad_view 再显示
```

### `L5513` — `mod node_class > mod tests > fn forwarding_agrees_with_the_module_decision_table()`

```rust
// PlayScreen 已可见再次命中 ⇒ 不重复拆广告
```

### `L5515` — `mod node_class > mod tests > fn forwarding_agrees_with_the_module_decision_table()`

```rust
// PlayScreen 未命中 + ads_slot + 可见 ⇒ 先 create_ad_view 再隐藏
```

### `L5519` — `mod node_class > mod tests > fn forwarding_agrees_with_the_module_decision_table()`

```rust
// background 未命中 ⇒ 不碰
```

### `L5524` — fn manager_counts_are_two_different_numbers()
- Scope: `mod node_class > mod tests`

```rust
/// 管理器计数：25 个槽、22 个注册点（两个数不是一回事）。
```

### `L5530` — `mod node_class > mod tests > fn manager_counts_are_two_different_numbers()`

```rust
// 表里的名字都是原版类名（首字母大写、带 Graphwar 前缀的占多数）
```

### `L5538` — fn ad_holder_class_is_the_module_class()
- Scope: `mod node_class > mod tests`

```rust
/// `Ad_holder` 的目标类名与模块常量一致。
```

### `L5550–L5556`

```rust
// ---------------------------------------------------------------------------
// 10. `show_pop_up` 与 `print_help_and_exit_if_requested`（2026-11-28 T109 落码）
//
// 这两条与 `user_args` 一起是 T97/T105 挂在「分母外真缺」里的 3 条（`fixtures/gap_rootnode.tsv`、
// `fixtures/denom_outside.tsv`）。三条体内都**没有** `panic::Location` ⇒ 527 分母看不见。
// T113 后续核验及实际命令行入口见 §11 和 tools/root_args_oracle.py。
// ---------------------------------------------------------------------------
```

### `L5558–L5561` — const POPUP_TABLE_ITEMS_OFFSET: usize = 0x18

```rust
/// 弹窗节点表在根节点里的字段偏移：`+0x18` 的 `items`、`+0x20` 的 hasher（hashbrown 形状）。
///
/// 档位：**观测**（`0x3a5d80 ldr x8,[x0,#0x18]` + `cbz` 空表短路；`0x3a5d98 bl hash_one`
/// 的 hasher 来自 `x0..`（对应 `+0x20`））。
```

### `L5564–L5566` — const POPUP_TABLE_STRIDE: usize = 0x28

```rust
/// 弹窗节点表的**槽位步长**：`0x28`（40 字节）。
///
/// 档位：**观测**（`0x3a5dac mov w24,#0x28` + `mneg` 算偏移）。
```

### `L5569–L5572` — const SHOW_POP_UP_VISIBLE: bool = true

```rust
/// `show_pop_up` 里那次置可见的实参：**`true`**。
///
/// 档位：**观测**（`0x3a5e80 mov x0, x19` + `0x3a5e84 mov w1,#0x1` + `0x3a5ea4 b 0x7e68e0`
/// = **尾调用** `CanvasItem::set_visible`，见符号名）。
```

### `L5575` — trait PopUpHost

```rust
/// `show_pop_up` 需要的宿主能力：按名字在**根节点的弹窗表**里取节点，并置可见。
```

### `L5577` — type Node: Copy
- Scope: `trait PopUpHost`

```rust
/// 节点句柄（原版是 `Gd<CanvasItem>`）。
```

### `L5580` — fn popup_by_name(&mut self, name: &str) -> Option<Self::Node>
- Scope: `trait PopUpHost`

```rust
/// `+0x18` 那张表按**字节串键**查（`0x3a5dfc bl memcmp` 比内容、`0x3a5de8` 比长度）。
```

### `L5583` — fn upcast_canvas_item(&mut self, node: Self::Node) -> Self::Node
- Scope: `trait PopUpHost`

```rust
/// `0x3a5e7c` 的 `check_rtti`（诊断名 `"upcast_ref"`，10 字节）。
```

### `L5586` — fn set_visible(&mut self, node: Self::Node, visible: bool)
- Scope: `trait PopUpHost`

```rust
/// `CanvasItem::set_visible`（`0x7e68e0`，**尾调用**）。
```

### `L5590–L5614` — fn show_pop_up<H: PopUpHost + ?Sized>(host: &mut H, name: &str) -> bool

```rust
/// `GraphwarRootNode::show_pop_up`（arm64 **`0x3a5d60`** / **328** B）：
/// `show_pop_up(name)` —— 按名字找到弹窗节点并 `set_visible(true)`。
///
/// 逐条指令：
///
/// ```text
/// 0x3a5d80  ldr x8,[x0,#0x18] ; cbz → 0x3a5e48(ret)   ; 表空 ⇒ 什么都不做
/// 0x3a5d98  bl BuildHasher::hash_one(&name)           ; 键 = 字节串（x1=ptr, x2=len）
/// 0x3a5dac  mov w24,#0x28                             ; 槽位步长 40
/// 0x3a5de8  cmp x19, x8                               ; 先比长度
/// 0x3a5dfc  bl memcmp                                 ; 再比内容
/// 0x3a5e68  sub x19, x27, #0x10                       ; 命中 ⇒ 值指针（节点）
/// 0x3a5e7c  bl RawGd::check_rtti("upcast_ref")        ; 0x3a5e70/0x3a5e78
/// 0x3a5e84  mov w1,#0x1                               ; 参数 = true
/// 0x3a5ea4  b CanvasItem::set_visible (0x7e68e0)      ; **尾调用**
/// ```
///
/// ⇒ 语义 = **"按名字显示一个弹窗"**（表里没有该名字 ⇒ 静默返回，不 panic —— 未命中臂
/// `0x3a5e48` 只有恢复寄存器 + `ret`）。
///
/// 档位：**观测**。返回值：原版无返回值，本层返回"是否命中并置了可见"。
///
/// ⚠️ 承载说明：原版这是 `GraphwarRootNode` 的方法，而本仓库的 `GraphwarRootNode` 类型定义在
/// `#[cfg(feature = "gdext-bindings")] mod node_class` 里（不带 gdext 特性就没有这个类型）
/// ⇒ 本层把它落成**同模块的自由函数**，第 1 个参数 `host` 就是原版的 `self`。
```

### `L5616` — `fn show_pop_up<H: PopUpHost + ?Sized>(host: &mut H, name: &str) -> bool`

```rust
// 0x3a5d80 的空表/未命中短路
```

### `L5620` — `fn show_pop_up<H: PopUpHost + ?Sized>(host: &mut H, name: &str) -> bool`

```rust
// 0x3a5e7c
```

### `L5622` — `fn show_pop_up<H: PopUpHost + ?Sized>(host: &mut H, name: &str) -> bool`

```rust
// 0x3a5e84 + 0x3a5ea4
```

### `L5627–L5629` — const CLAP_ERROR_KIND_OFFSET: usize = 0xdd

```rust
/// clap 的 `ErrorKind` 字节在 `clap_builder::error::ErrorInner` 里的偏移：`+0xdd`。
///
/// 档位：**观测**（`0x3ab1d4 ldrb w8,[x19,#0xdd]`）。
```

### `L5632–L5634` — const CLAP_PRINT_KINDS_MASK: u8 = 0x2

```rust
/// 判定"这是 help/version 请求"的位掩码：`0x2`。
///
/// 档位：**观测**（`0x3ab1dc orr w8, w8, #0x2`）。
```

### `L5637–L5641` — const CLAP_PRINT_KINDS_EQ: u8 = 0x0e

```rust
/// 掩码后的比较值：`0xe`（= 14）。
///
/// 档位：**观测**（`0x3ab1e0 cmp w8, #0xe`）。
///
/// Linux 0x3b52bb 观测帮助为 0x0c、版本为 0x0e。见 fixtures/root_args_truth.jsonl。
```

### `L5644–L5646` — const CLAP_ERROR_INNER_SIZE: usize = 0xe0

```rust
/// `clap_builder::error::ErrorInner` 的大小：**224 字节**（`0xe0`）、对齐 8。
///
/// 档位：**观测**（`0x3ab1f4 mov w1,#0xe0` + `0x3ab1f8 mov w2,#0x8` 传给 `__rust_dealloc`）。
```

### `L5649` — enum HelpOutcome

```rust
/// [`GraphwarRootNode::print_help_and_exit_if_requested`] 的两种结局。
```

### `L5652` — `enum HelpOutcome`

```rust
/// 不是 help/version 请求 ⇒ **继续**（原版接着走别的分支）。
```

### `L5654` — `enum HelpOutcome`

```rust
/// 是 ⇒ `Error::print(..)` + `stdout().flush()` + `fflush(0)` + `_exit(0)`。
```

### `L5658` — fn classify_cli_error(error_kind: Option<u8>) -> HelpOutcome

```rust
/// 原版错误字节的独立判据。运行时使用 clap 的枚举，不读取库的私有布局。
```

### `L5661` — inline: `return HelpOutcome::Proceed;`

```rust
// 0x3ab1c8 的非 Err 臂
```

### `L5663` — `fn classify_cli_error(error_kind: Option<u8>) -> HelpOutcome`

```rust
// 0x3ab1dc + 0x3ab1e0 的判据：**或上 0x2 再比 0xe**
```

### `L5672–L5698`

```rust
// ---------------------------------------------------------------------------
// 11. `user_args` 与命令行参数表（2026-11-28 T113 落码）
// ---------------------------------------------------------------------------
//
// Android 0x3ab2bc 仅负责分隔和复制。派生体 0x3b0bd8（5752 B）交给
// clap 生成，选项来源见 fixtures/user_args_table.tsv。
//
// # `user_args` 逐条指令（arm64 `0x3ab2bc`）
//
// ```text
// 0x3ab2e4  bl std::env::args()                  ; 进程 argv
// 0x3ab2f0  bl Vec<String>::from_iter            ; 收集成 Vec<String>
// 0x3ab334  ldr x12,[elem,#0x10] ; 0x3ab338 cmp x12,#2     ; 只认长度 == 2 的元素
// 0x3ab344  ldrh w11,[ptr] ; 0x3ab348 cmp w11,w10          ; w10 = 0x2d2d = "--"
// 0x3ab350  ...                                  ; 命中 ⇒ 算「后面还有几个」（x25 = len-1-index）
// 0x3ab3a0  mov x8,#0x7267 / movk #0x7061,lsl16 / movk #0x7768,lsl32 / movk #0x7261,lsl48
// 0x3ab3c0  str x8,[x0]                          ; 首元素 = "graphwar"（8 字节）
// 0x3ab490  add x23, x8, #0x18                   ; 从命中项**下一个**开始
// 0x3ab4ac  bl String::clone                     ; 逐条克隆
// 0x3ab328  cmp x8,x26 ; b.eq 0x3ab380           ; 扫完没命中 ⇒ 只造 ["graphwar"]
// ```
//
// ⇒ **`user_args()` = `["graphwar"] ++ argv[pos("--")+1..]`**，`pos` 取**第一个** `"--"`
// （命中即跳进构造臂，不再扫）。
//
// 例如没有前导分隔符时，`--broker-address …` 不会到达解析器。长选项为连字符，
// `broker_address` 同时也是可用别名，见 fixtures/root_args_truth.jsonl。
```

### `L5700–L5703` — const USER_ARGS_PROGRAM_NAME: &str = "graphwar"

```rust
/// 合成 argv[0]：**`"graphwar"`**（8 字节，`0x3ab3a0`–`0x3ab3b8` 的四条 `movk` 拼出
/// `0x7261_7768_7061_7267`，`0x3ab3c0 str x8,[x0]` 写进新分配的首元素）。
///
/// 档位：**观测**。
```

### `L5706–L5708` — const USER_ARGS_SEPARATOR: &str = "--"

```rust
/// 分隔符：**`"--"`**（长度 2 + 前两字节 `0x2d2d`）。
///
/// 档位：**观测**（`0x3ab310 mov w10,#0x2d2d` + `0x3ab338 cmp x12,#2` + `0x3ab348 cmp w11,w10`）。
```

### `L5711–L5716` — fn user_args_from<I>(argv: I) -> Vec<String>

```rust
/// `user_args` 的**纯函数内核**：给定完整 argv（含 argv[0]），返回 clap 实际看到的参数表。
///
/// 规则（与 `0x3ab2bc` 逐条对应）：
/// 1. 首元素固定是 [`USER_ARGS_PROGRAM_NAME`]（**原版合成的**，不是进程真实 argv[0]）；
/// 2. 从 argv 里找**第一个** [`USER_ARGS_SEPARATOR`]，把它**之后**的元素按原样接上；
/// 3. 没有分隔符 ⇒ **只剩** `["graphwar"]`（分隔符之前的参数**全部丢弃**）。
```

### `L5721` — `fn user_args_from<I>(argv: I) -> Vec<String>`

```rust
// 0x3ab2f0：收集成 Vec<String>（原版是 std::env::args().collect()）
```

### `L5723` — `fn user_args_from<I>(argv: I) -> Vec<String>`

```rust
// 0x3ab380 / 0x3ab3a0：先造出只有 "graphwar" 的那个 Vec
```

### `L5726` — `fn user_args_from<I>(argv: I) -> Vec<String>`

```rust
// 0x3ab330–0x3ab34c：找第一个 len==2 且字节为 "--" 的元素
```

### `L5728` — `fn user_args_from<I>(argv: I) -> Vec<String>`

```rust
// 0x3ab490：从 pos+1 开始逐条 clone（等价于 all[pos+1..].iter().cloned()）
```

### `L5734–L5735` — struct Args

```rust
/// Android 0x3b0bd8/0x3b2250 的 clap 派生体。五个隐藏别名都由 Linux
/// 0x3aab20 实测接受，长名和帮助文本参照 `CLI_ARG_TABLE`。
```

### `L5753` — struct StartupOptions

```rust
/// Linux 0x3a27c6 时仍在栈和寄存器中的五个值，类型名为复原端所加。
```

### `L5764` — fn startup_from(argv: Vec<String>, mut log: impl FnMut(u32, String)) -> StartupOptions
- Scope: `impl Args`

```rust
/// 根节点初始化时再次解析。clap 报错整组回退，两个 SocketAddr 各自失败。
```

### `L5769` — `impl Args > fn startup_from(argv: Vec<String>, mut log: impl FnMut(u32, String)) -> StartupOptions`

```rust
// 0x3a24af..0x3a24d3
```

### `L5778` — `impl Args > fn startup_from(argv: Vec<String>, mut log: impl FnMut(u32, String)) -> StartupOptions`

```rust
// 0x3a2564 / 0x3a26af。与在线目录内容的解析不同，此处没有 trim。
```

### `L5799` — fn user_args() -> Vec<String>
- Scope: `impl GraphwarRootNode`

```rust
/// Android 0x3ab2bc / Linux 0x3b5390。保留首个分隔符之后的所有参数。
```

### `L5804–L5805` — fn print_help_and_exit_if_requested()
- Scope: `impl GraphwarRootNode`

```rust
/// Android 0x3ab19c / Linux 0x3b5290。只处理主动请求的帮助、版本。
/// 其他解析错误留给创建根节点时的第二次解析，首次解析不打印它们。
```

### `L5813–L5814` — `impl GraphwarRootNode > fn print_help_and_exit_if_requested()`

```rust
// SAFETY: fflush(NULL) 刷新所有 C 输出流，随后按原版 0x3b5370
// 直接退出进程。调用点在 Core，尚未创建游戏节点和后台线程。
```

### `L5824` — struct CliArgSpec

```rust
/// 一条 CLI 参数的实测规格。
```

### `L5827` — `struct CliArgSpec`

```rust
/// `Arg::new(<id>)` 的 id（= 原版 `Args` 的字段名）。
```

### `L5829` — `struct CliArgSpec`

```rust
/// `.long(...)` 的长名（kebab-case）。
```

### `L5831` — `struct CliArgSpec`

```rust
/// `.value_names([...])` 的显示名（= id 的大写形式）。
```

### `L5833` — `struct CliArgSpec`

```rust
/// `help` 原文。
```

### `L5835` — `struct CliArgSpec`

```rust
/// 值类型：`true` = `u16`（端口），`false` = `String`（地址）。
```

### `L5837` — `struct CliArgSpec`

```rust
/// 解析完默认值后字段是否必须有值（`from_arg_matches_mut`）。
```

### `L5839` — `struct CliArgSpec`

```rust
/// id / value_name / help / long 四个串在 `.rodata` 的槽地址（arm64）。
```

### `L5843–L5859` — const CLI_ARG_TABLE: [CliArgSpec; 5] = [

```rust
/// `#[derive(Args)]` 生成的 5 条命令行参数（= `Args` 结构体的 5 个字段）。
///
/// 档位：**观测**（id / long / value_name / help 四条串各有 `.rodata` 槽地址与长度，
/// `from_arg_matches_mut` 的 `try_remove_one` 长度、`Error::raw` 次数、`Arg::value_parser`
/// 的 `ValueParserFactory` 单态类型都互相对上）。五个显示名与默认值另经 Linux 帮助输出核验。
///
/// 取证链（arm64）：
/// * `augment_args` **`0x3b0bd8`** / 5752 B：5 次 `Arg::value_names`、3 次
///   `_<u16 as ValueParserFactory>::value_parser`（`0x3b1178`/`0x3b1518`/`0x3b1890`）、
///   2 次 String 的 `Arg::value_parser`，5 次 `StyledStr::from`（help 串，长度 149/43/30/95/152）；
/// * `FromArgMatches::from_arg_matches_mut` **`0x3b2250`** / 860 B：5 次 `try_remove_one`，
///   长度依次 **14 / 14 / 11 / 11 / 20**（= 5 个 id 的字节数），其中 u16 那份单态被
///   **14/11/11** 三处用（⇒ 3 个端口），String 那份被 **14/20** 两处用（⇒ 2 个地址）；
///   随后 2 次 `clap_builder::error::Error::raw`（长度 **64** = `"The following required
///   argument was not provided: broadcast_port"`、**61** = 同句 + `logger_port`）
///   这两个字段有默认值，原版 Linux `-- --help` 分别显示 42968、46868。
/// * 命令名/版本：`Command::new("Graphwar II")` + 版本 `"0.1.0"`（`.rodata 0x19afd2` / `0x19afdd`）。
```

### `L5908–L5910` — const CLI_COMMAND_NAME: &str = "Graphwar II"

```rust
/// `Command::new(...)` 的命令名：**`"Graphwar II"`**（`.rodata 0x19afd2`，11 字节）。
///
/// 档位：**观测**（`augment_args` 里唯一一次 `StyledStr::from` 长度 11 的调用）。
```

### `L5913–L5917` — const CLI_VERSION: &str = "0.1.0"

```rust
/// clap 报的版本号：**`"0.1.0"`**（`.rodata 0x19afdd`，5 字节）。
///
/// 档位：**观测**（紧跟命令名之后的 5 字节，与 `Command::version` 的取用点相邻）。
///
/// ⚠️ 与游戏版本 `2.0.60`（`graphwar_version_get_full_version`）**不是同一个东西**。
```

### `L5928` — fn first_element_is_the_synthesized_program_name()
- Scope: `mod user_args_tests`

```rust
/// 合成 argv[0] 是 `"graphwar"`（8 字节），且**真实 argv[0] 被丢弃**。
```

### `L5932` — inline: `assert_eq!(USER_ARGS_PROGRAM_NAME.len(), 8);`

```rust
// str x8,[x0] 写 8 字节
```

### `L5937` — fn only_arguments_after_the_separator_survive()
- Scope: `mod user_args_tests`

```rust
/// 只取 `--` **之后**的参数；`--` 本身不进结果。
```

### `L5944` — fn without_separator_everything_is_dropped()
- Scope: `mod user_args_tests`

```rust
/// 没有 `--` ⇒ 只剩 `["graphwar"]`（前面的 `--broker-address` 也会被丢弃）。
```

### `L5954` — fn the_first_separator_wins()
- Scope: `mod user_args_tests`

```rust
/// 取**第一个** `--`（命中即跳进构造臂，不再扫）。
```

### `L5961–L5962` — fn only_the_exact_two_byte_separator_matches()
- Scope: `mod user_args_tests`

```rust
/// 判据是「长度 == 2 且两字节 == `--`」：不是 `--` 的 2 字节串不命中，
/// 更长的 `--xxx` 也不命中（`0x3ab338 cmp x12,#2` + `0x3ab348 cmp w11,w10`）。
```

### `L5976` — fn real_argv_starts_with_the_synthesized_name()
- Scope: `mod user_args_tests`

```rust
/// 真进程 argv 也必须走同一条规则（本测试跑在 `cargo test` 里，argv 里没有 `--`）。
```

### `L5984` — fn cli_arg_table_matches_the_binary_lengths()
- Scope: `mod user_args_tests`

```rust
/// 参数表：5 条、3 个端口、2 个必填，且每条串的字节数必须等于反汇编里读出的长度。
```

### `L5990` — `mod user_args_tests > fn cli_arg_table_matches_the_binary_lengths()`

```rust
// 必填的正好是两个端口（Error::raw 的两条消息只点名这两个）
```

### `L5993` — `mod user_args_tests > fn cli_arg_table_matches_the_binary_lengths()`

```rust
// 长度（= .rodata 里紧邻槽之间的差，全部由反汇编的 (ptr,len) 实参读出）
```

### `L6008` — `mod user_args_tests > fn cli_arg_table_matches_the_binary_lengths()`

```rust
// value_name 必须就是 id 的大写
```
