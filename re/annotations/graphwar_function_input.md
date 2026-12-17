# Reverse-Engineering Annotations: `src/graphwar_function_input.rs`

- **Baseline source**: `master @ 670cee9f` (`src/graphwar_function_input.rs`)
- **Current location**: `src/graphwar_function_input.rs`
- **Migrated comment lines**: 612 full-line comments (295 evidence-bearing lines)

> Verbatim reverse-engineering comments (addresses, disassembly, constant bit patterns,
> behavioral derivations, and evidence grades) preserved from `master` so `src/*.rs`
> can remain concise English source code without losing any analytical evidence.

## Module Header Documentation

### `L1–L110`

```rust
//! `graphwar_function_input.rs` —— **函数输入框**（原版 `GraphwarFunctionInput`）。
//!
//! # 这个模块是什么
//!
//! 原版的函数输入框是 `godot::LineEdit` 的 **Rust 子类**（gdext：`ILineEdit` +
//! `GodotClass` + `ImplementsGodotApi` + `ImplementsGodotVirtual`），**不是** `.tscn`
//! 里的 LineEdit 节点：它下面没有 `LineEdit` / `TextEdit` 子节点
//! （`docs/06-verification.md` (6-15.3) 的运行时观测），文字状态在 Rust 侧。
//! `ready` 将根 Window 的尺寸信号和输入框自身的两条文本信号接回本类方法，见 [`SIGNAL_WIRING`]。
//!
//! # 地址约定
//!
//! 未显式标为 Windows VA/RVA 的地址是 **ELF 虚地址（vaddr，`objdump` 口径）**；
//! Ghidra / REA 地址 = 本文件地址 + `0x100000`（只加一次，见 `AGENTS.md`）。
//! `.rodata` 的 `Address == Offset`，所以字面量地址可以直接与 `strings -a -t x` 对齐。
//!
//! # 证据档位（`AGENTS.md` §0 第 3 条）
//!
//! * **观测** —— 能指到具体指令地址 / 具体 `.rodata` 字节；
//! * **推断** —— 有依据但没证，写明缺什么；
//! * **未知** —— 没解出来。
//!
//! `cargo test` 全绿只是回归保护，**不构成复原证据**（`AGENTS.md` §0.2）。
//!
//! # 名字从哪来
//!
//! `fixtures/name_to_addr.tsv` 里本模块有 **15 个原版方法名 / 23 个锚**，其中
//! **7 个是"唯一锚"**（两侧 `panic::Location` 一对一）。这 7 个本轮**逐条复核通过**：
//! 锚点行号集合与地址一一对上，且锚的**数量**与表里记录的条数一致——
//!
//! | 方法名（原版） | vaddr | 锚行号集合 | 锚数 | 复核 |
//! |---|---|---|---|---|
//! | `force_update_cb` | `0x4f2200` | `327:133, 332:62, 337:47, 341:49, 343:68` | 5 | ✅ 表里写「5 个双向唯一锚」 |
//! | `move_caret_left` | `0x4f3210` | `253:63` | 1 | ✅ |
//! | `move_caret_right` | `0x4f3910` | `145:63, 151:86, 160:86, 171:86, 182:86, 189:74` | 6 | ✅ 表里写「6 个」 |
//! | `delete_token_at_caret` | `0x4f44c0` | `97:63` | 1 | ✅ |
//! | `delete_token_after_caret` | `0x4f4a60` | `198:63, 204:86, 214:86, 226:86, 238:86, 246:78` | 6 | ✅ 表里写「6 个」 |
//! | `ready` | `0x4fd1b0` | `508:43` | 1 | ✅ |
//! | `process` | `0x4fd4a0` | `521:133, 523:58, 528:45, 530:51, 535:51, 550:45, 550:96, 558:53, 602:55, 607:68` | 10 | ✅ 表里写「10 个」 |
//!
//! ⇒ `fixtures/name_to_addr.tsv` 与本模块的反汇编**没有冲突**。
//! 复核口径与一处**工具**冲突见 [`VERIFICATION_NOTE`]。
//!
//! # 入口和处理顺序
//!
//! [`FUNCTIONS`] 收录含 Location 的入口及部分无锚助手。另有直接调用链
//! 0x3f06b0 → 0x4f2010 / 0x4f31a0 / 0x4f53d0 等，见函数管理器探针。
//!
//! ## 1. 更新回调先收到原文，后续才去掉 ASCII 空格
//!
//! `force_update_cb`（`0x4f2200`）在 `0x4f28be`–`0x4f28dc` 调 `str::replace`
//! （`0x502d20`；全二进制只有 3 个调用者，另两个在 `MathFunction::new`）：
//!
//! ```text
//! 0x4f28b6  movq $0x0,(%rsp)          ; to.len   = 0   （第 7 个参数在栈上）
//! 0x4f28be  lea  -0x32e424(%rip),%rcx ; from.ptr = 0x1c44a1
//! 0x4f28c5  lea  0x108(%rsp),%rdi     ; out
//! 0x4f28cd  mov  $0x1,%r8d            ; from.len = 1
//! 0x4f28d3  mov  $0x1,%r9d            ; to.ptr   = 1     （空 &str 的非空对齐指针）
//! 0x4f28d9  mov  %rbx,%rsi            ; self.ptr
//! 0x4f28dc  call 502d20               ; str::replace
//! ```
//!
//! `0x1c44a1` 处的那个字节是 **`' '`（0x20）**——它夹在两个相邻字面量
//! `"FxTextureButton"` 与 `"delete_char_at_caret"` 之间，是**独立的 1 字节字面量**。
//! ⇒ 原版做的是 **`text.replace(' ', "")`**，见 [`strip_spaces`]。
//!
//! 除此之外输入框**不**转 π、**不**补 `*`、**不**动其它空白、**不**小写化：
//! 全模块引用的 9 条字面量里没有 `"π"`、没有 `"*"`、没有第二个空白串。
//!
//! ## 2. 真正吃 π / 隐式乘 / `log`=log10 的是**解析器**
//!
//! `MathFunction::new`（`0x4ed670`，见 `docs/03-function-language.md` §1）入口处：
//!
//! ```text
//! 0x4ed7a3  movzbl (%r15,%rax,1),%ecx  ; c = s[i]
//! 0x4ed7a8  lea    -0x41(%rcx),%esi    ; c - 'A'
//! 0x4ed7ab  cmp    $0x1a,%sil
//! 0x4ed7af  setb   %sil                ; 大写 ASCII？
//! 0x4ed7b3  shl    $0x5,%sil           ;  +0x20
//! 0x4ed7b7  or     %cl,%sil
//! 0x4ed7ba  mov    %sil,(%r15,%rax,1)  ; 就地写回 ⇒ ASCII 小写化
//! ...
//! 0x4ed7ce  lea 0x1c4342(%rip) -> rcx  ; from = "pi"(2)   to = 0x1c4344 "n"(1)
//! 0x4ed831  lea 0x1c4345(%rip) -> rcx  ; from = "π"(2B)   to = 0x1c4344 "n"(1)
//! 0x4ed884  lea 0x1c4347(%rip) -> rsi  ; 77 字节 token 模式 → 引擎调用
//! ```
//!
//! ⇒ **`pi`→`n`、`π`→`n` 发生在解析器里，不在输入框里**；
//! 隐式乘不是文本变换，是解析规则（`docs/03` §6）。77 字节的 token 模式
//! （`0x1c4347`，逐字节**观测**）：
//!
//! ```text
//! [0-9]*\.?[0-9]+|\(|\)|x|y'|y|\+|-|\*|/|\^|sqrt|log|abs|sin|cos|tan|ln|n|exp|e
//! ```
//!
//! `tools/math_function_oracle.py` 在无 Godot 的环境运行 0x4ed670，
//! 匹配边界和词元输出见 `math_function.rs` 与 docs/03-function-language.md。
//!
//! # 物理键盘（`gui_input`）
//!
//! 观测。`tools/function_input_oracle.py` 从虚方法注册闭包 `0x4f8dc0` 跟到
//! `0x4fedc0`。非键盘事件、松开、自动重复直接返回。键帽 `^` 且
//! Unicode 为 0 时插入单个 `^`。否则两张跳转表 `0x1c3d5c` / `0x1c4074`
//! 与三处直接比较共命中 43 个字符，插入带 `^` 前缀的两字符文本。
//! 例如 `²` → `^2`，`Â` → `^A`。其余字符（含 Unicode 94）由 LineEdit 处理。
//!
//! 命中后顺序为插入、延迟 `force_update_cb`、`accept_event`。这一路
//! 不检查 `editable`。原版聚焦的只读框见 `tools/function_button_live.py`。
//!
```

### `L112–L138`

```rust
//! # 编辑模型：按 token 移动/删除，落地成 N 次基类退格
//!
//! 〔观测〕两个删除方法共用 [`FN_DELETE_CHARS_AT_CARET`]（`0x4f4410`）。
//! 循环每次排入一次 `delete_char_at_caret`（字面量 `0x1c44a2`，长度 20）。
//! 实际退格会发出 `text_changed`，信号顺序见 `tools/scene_signals.py`。
//!
//! ```text
//! 0x4f4446  call 4ddb40                 ; 取对象
//! 0x4f444b  mov  $0xa,%edx
//! 0x4f4453  lea  "upcast_ref"(10)       ; 基类引用
//! 0x4f447a  call 39fe10                 ; NameCall：方法名 = "delete_char_at_caret"(0x14)
//! 0x4f448c  dec  %ebx
//! 0x4f448e  jne  0x4f4440               ; 循环 N 次
//! ```
//!
//! ⇒ "token 有多长"这个**判据本身**内联在四个方法里（各自调 `0x3e90f0` 若干次，
//! 那是 `str`/`String` 的字符迭代辅助）。**T80 已解开**：判据是四张写死在立即数里的
//! 字符串表（[`DELETE_TOKEN_TOKENS_AT_CARET`] / [`DELETE_TOKEN_TOKENS_AFTER_CARET`]），
//! 见本文件第 7 节。光标移动与同方向的删除共用匹配表。
//!
//! # 提交路径
//!
//! 观测：0x4f2200 读取 LineEdit 原文，0x4f231c 调用 +0x58 回调，
//! 0x3a54e0 将文本写到后端 +0xe0。0x4270eb 调用 0x4f4250，后者
//! 只传入四字节的 `fire`（0x4f4269..0x4f4275），随后调用 grab_focus(false)。
//! 提交信号自带的 GString 在 0x4f42c8 释放。0x3a55e0 转调后端
//! 0x514a10，此时才克隆缓存文本。见 tools/function_button_oracle.py。
```

### `L1312–L1372`

```rust
//! # Godot 绑定
//!
//! 原版的 `GraphwarFunctionInput` 继承 `LineEdit`。文字与光标由基类持有。
//! 本模块的 gdext 入口与离线验证共用物理按键、按钮编辑和回合逻辑。
//! 接口中的计数器、自定义信号和 Callable 订阅供检查脚本使用。
//!
//! # 与原版的差别（逐条，别当成"已复原"）
//!
//! | 项 | 原版 | 本文件 | 档位 |
//! |---|---|---|---|
//! | 基类 / trait | `LineEdit` + `ILineEdit` | 同 | **观测** |
//! | `ready` 的 3 条连接 | 根 Window 的 `size_changed` + 自身的 `text_changed`/`text_submitted` → 三个 `#[func]` | 同（发射者有 Windows COFF 调用链证据，名字取自 [`graphwar_function_input::SIGNAL_WIRING`]） | **观测** |
//! | 尺寸回调 / 初次布局 | 根连接后调用 `update_sizes`，`on_size_changed` 也调用它 | 自身 viewport 宽度 / 30，按 UTF-8 字节数与 0.55 宽度系数缩小，写自身 `font_size`；Windows RVA `0x35b00` | **观测** |
//! | 文本预处理 | `force_update_cb` 里 `str::replace(' ', "")` | 调 [`graphwar_function_input::strip_spaces`]（同一份） | **观测** |
//! | `pi`/`π` → `n`、小写化 | **不在输入框**，在 `MathFunction::new`（解析器） | **本类不做**（也不该做） | **观测** |
//! | `gui_input` | 按下且非重复，死键或 43 项折叠 | `read_key`，沿用插入方法和延迟刷新 | **观测** |
//! | `^` | `get_key_label() == 94 && get_unicode() == 0` | 同 | **观测** |
//! | token 边界（`delete_token_*` 的 N） | 四张立即数表（5/4/3/2 字符），见 `DELETE_TOKEN_TOKENS_*` | 调 `token_len_at_caret` / `token_len_after_caret`（同一份表） | **观测** |
//! | `process` | 区分本地新回合与只读同步 | 节点按名查根、取后端，依回合号判新回合 | **观测**（§105 还有跨局实测） |
//! | 提交路径 | `[+0x68]` 的 dyn 回调只收 `"fire"` | 后端从更新回调缓存取文本 | **观测** |
//!
//! # 开发版检查接口（玩家构建不包含额外信号和记录器）
//!
//! ```text
//! cargo build --release --features gdext-bindings
//! cp $CARGO_TARGET_DIR/release/libgw2_rebuild.so client/libgw2_rebuild.so
//! godot --headless --path client --import
//! godot --headless --path client --script res://tools/signal_classes_check.gd
//! ```
//!
//! ```text
//! GraphwarFunctionInput : LineEdit
//!
//!
//!   signal expression_changed(expression: String)   # 自造：去空格之后
//!   signal function_submitted(text: String)         # 自造：提交（文本原样）
//!
//!   on_text_change(new_text) / on_text_submitted(text) / on_size_changed()
//!   force_update_cb() -> String               # 读 get_text() → 去空格 → 变了就发信号
//!   expression() -> String                    # 最近一次去空格的结果
//!
//!   subscribe(cb: Callable) -> int            # 替代方案
//!   subscribe_native_probe() -> bool          # 原版形态：设那个单 dyn 回调
//!   gui_input_call_count() / text_change_count() / submit_count() -> int
//!   size_changed_count() / ready_call_count() / process_call_count() -> int
//!   expression_emit_count() / submit_emit_count() -> int
//!   fire_captured() / callable_captured() / fire_log() -> String
//!   insert_count() -> int
//! };
//! ```
//!
//! # 必须知道的三条（本轮实测）
//!
//! 1. `--script` 可用 `Viewport.push_input` 向聚焦输入框派发按键，见 `tools/function_button_live.gd`。
//!    `Input.parse_input_event` 的异步派发另见 `client/tools/signal_classes_check.gd`。
//! 2. **信号名与处理函数名不同名**（`text_changed` → `on_text_change`），所以这里的
//!    `connect` 必须给两个不同的名字 —— 与 `GraphwarButton` 那条"同名"正好对照。
//! 3. **`Callable` 不能当 `#[export]` 属性**：gdext 的 `impl_property_by_godot_convert!`
//!    对 `Callable`/`Signal`/`Rid` 只生成 `SimpleVar`、**不生成 `Export`**
//!    （`godot-core-0.5.5/src/registry/property/mod.rs` 的 `no_export` 分支）；
//!    想把它暴露给编辑器只能加 `#[var]` 而不是 `#[export]`。见 `docs/16-client.md` §35.6。
```

## Item & Inline Reverse-Engineering Comments

### `L140–L142`

```rust
// ---------------------------------------------------------------------------
// 1. 函数表
// ---------------------------------------------------------------------------
```

### `L144` — const CLASS: &str = "GraphwarFunctionInput"

```rust
/// 原版类名（gdext 类名，`.rodata` `0x1c41e1`，长度 `0x15` = 21）。档位：**观测**。
```

### `L147` — const SOURCE_FILE: &str = "src/graphwar_function_input.rs"

```rust
/// 原版源文件名（`panic::Location` 的 `file` 段；`.rodata` 里也有同一串）。档位：**观测**。
```

### `L150` — const VERIFICATION_NOTE: &str = "\

```rust
/// 本文件的复核口径注记。
```

### `L155` — inline: `'SkinsVbox'/'res:`

```rust
//shop_button_entry.tscn' 的函数），而真正引用该 Location 的指令是
```

### `L159` — enum Grade

```rust
/// 证据档位。
```

### `L162` — `enum Grade`

```rust
/// 观测：地址 / 字节可指。
```

### `L164` — `enum Grade`

```rust
/// 推断：有依据，缺一项证据。
```

### `L168` — struct FunctionEntry

```rust
/// 单条函数的证据记录。
```

### `L171` — `struct FunctionEntry`

```rust
/// ELF 虚地址（`objdump` 口径）。Ghidra = 本值 + `0x100000`。
```

### `L173–L174` — `struct FunctionEntry`

```rust
/// 函数跨度，gui_input 用 ELF FDE，其余沿用线性起点间距。
/// 读法见 [`LINEAR_END_CAVEAT`]。
```

### `L176` — `struct FunctionEntry`

```rust
/// 原版方法名；`None` = 没有 Location 锚，名字没落地。
```

### `L178` — `struct FunctionEntry`

```rust
/// 本文件里指向它的记号名（便于交叉引用）。
```

### `L180` — `struct FunctionEntry`

```rust
/// 角色（一句话）。
```

### `L182` — `struct FunctionEntry`

```rust
/// 档位（地址归属的档位）。
```

### `L186` — const LINEAR_END_CAVEAT: &str = "\

```rust
/// 线性函数边界表的坑。
```

### `L191–L192` — const FN_REGISTER_A: u64 = 0x4e6d_c0

```rust
/// 〔观测〕原版 434:1 的四项按读写区分，见 `fixtures/gdext_registration.tsv`。
/// `__register_methods` 经 0x500810 注册方法。
```

### `L194` — const FN_REGISTER_B: u64 = 0x4e6f_40

```rust
/// `__register_constants` 调用空回调 0x500570。
```

### `L196` — const FN_REGISTER_C: u64 = 0x4e9e_e0

```rust
/// InherentImpl 项保存 0x40e670，依次调用 A、B。
```

### `L198` — const FN_REGISTER_D: u64 = 0x4ea2_d0

```rust
/// 在 0x9c1078 下分别追加方法、常量回调。
```

### `L200` — const FN_REGISTER_E: u64 = 0x4ea0_80

```rust
/// ITraitImpl，Location 466:1。
```

### `L202` — const FN_CLASS_INIT: u64 = 0x4ea4_80

```rust
/// Struct，Location 27:10。
```

### `L204` — const FN_FORCE_UPDATE_CB: u64 = 0x4f22_00

```rust
/// `force_update_cb`（原版名；5 个唯一锚）。
```

### `L206` — const FN_MOVE_CARET_LEFT: u64 = 0x4f32_10

```rust
/// `move_caret_left`（原版名；1 个唯一锚）。
```

### `L208` — const FN_MOVE_CARET_RIGHT: u64 = 0x4f39_10

```rust
/// `move_caret_right`（原版名；6 个唯一锚）。
```

### `L210` — const FN_DELETE_TOKEN_AT_CARET: u64 = 0x4f44_c0

```rust
/// `delete_token_at_caret`（原版名；1 个唯一锚）。
```

### `L212` — const FN_DELETE_TOKEN_AFTER_CARET: u64 = 0x4f4a_60

```rust
/// `delete_token_after_caret`（原版名；6 个唯一锚）。
```

### `L214` — const FN_READY: u64 = 0x4fd1_b0

```rust
/// `ready`（原版名；1 个唯一锚；虚拟 `ready` 的实现）。
```

### `L216` — const FN_PROCESS: u64 = 0x4fd4_a0

```rust
/// `process`（原版名；10 个唯一锚；虚拟 `process` 的实现）。
```

### `L218–L225` — const FN_GUI_INPUT: u64 = 0x4fed_c0

```rust
/// `gui_input`（虚拟 `gui_input` 的实现）。无 Location 锚，通过注册链与 ELF 执行观测。
///
/// 定位链（三步都可指）：
/// 1. `.rodata` `0x1c46c9` = `"gui_input"`（9 字节）；
/// 2. 唯一引用它的是注册闭包 `0x4f8dc0`（同一闭包也引用类名 `0x1c41e1`），
///    该闭包调用的 trampoline 是 `0x425a20`；
/// 3. `0x425a20` 里 `0x425c04` 处 `call *0x9bb7c8` → `R_X86_64_RELATIVE` 槽
///    `0x9bb7c8` 的 addend = **`0x4fedc0`**。
```

### `L227` — const FN_INSERT_TEXT: u64 = 0x4f43_20

```rust
/// 观测：立即插入文本，延迟调用 `force_update_cb`。
```

### `L229` — const FN_CALL_FIRE: u64 = 0x4f42_50

```rust
/// 观测：向 dyn 回调传 `fire`，再调用 `grab_focus`。
```

### `L231` — const FN_DELETE_CHARS_AT_CARET: u64 = 0x4f44_10

```rust
/// 观测：循环 N 次 `call_deferred("delete_char_at_caret")`。
```

### `L234` — const FUNCTIONS: [FunctionEntry; 17] = [

```rust
/// 17 条函数记录（13 有锚 + 4 无锚），**按地址升序**。
```

### `L374` — fn function_at(vaddr: u64) -> Option<&'static FunctionEntry>

```rust
/// 按地址找记录。
```

### `L379` — fn named_functions() -> Vec<&'static FunctionEntry>

```rust
/// 有原版名字的那 7 条（`name_to_addr.tsv` 唯一锚）。
```

### `L384` — fn ghidra(vaddr: u64) -> u64

```rust
/// Ghidra / REA 地址（= vaddr + `0x100000`）。
```

### `L389–L391`

```rust
// ---------------------------------------------------------------------------
// 2. gdext 面：导出方法、虚拟方法、信号接线
// ---------------------------------------------------------------------------
```

### `L393–L398` — struct MethodRegistration

```rust
/// 一个导出方法（`#[func]`）的注册记录。
///
/// ⚠️ `closure_a` / `closure_b` 是一对注册闭包（都用 `&str` 名字 + 两三个代码指针
/// 拼一条 `ClassMethodInfo`）。哪个是 ptrcall、哪个是 varcall **没有**逐指令确认
/// （`docs/19-android.md` §3.0.3 在 arm64 上把两者的差别记作"闭包里的两个
/// `ClassMethodInfo::register_extension_class_method`"），所以这里按 A/B 记，不硬指。
```

### `L401` — `struct MethodRegistration`

```rust
/// Godot 侧名字（`.rodata` 字面量）。
```

### `L403` — `struct MethodRegistration`

```rust
/// 名字字面量的 vaddr。
```

### `L405` — `struct MethodRegistration`

```rust
/// `name.len()`（指令立即数 `mov $len,%ecx` / `movl $len,N(%rsp)`）。
```

### `L407` — `struct MethodRegistration`

```rust
/// 第一个注册闭包。
```

### `L409` — `struct MethodRegistration`

```rust
/// 第二个注册闭包。
```

### `L411` — `struct MethodRegistration`

```rust
/// `closure_a` 调用的 trampoline（方法体被内联在 gdext `handle_fallible_call` 里）。
```

### `L413` — `struct MethodRegistration`

```rust
/// `closure_b` 调用的 trampoline。
```

### `L417–L420` — const EXPORTS: [MethodRegistration; 4] = [

```rust
/// **导出方法 4 个**。档位：**观测**。
///
/// 依据：8 个注册闭包（`0x4f1390..0x4f1960`）每个都引用「类名 `0x1c41e1` + 一个
/// 方法名」，四条名字与 `docs/18-build.md` §6.5 从扩展 API 导出的方法表逐一对应。
```

### `L460` — struct VirtualRegistration

```rust
/// 一个虚拟方法的注册记录。
```

### `L463` — `struct VirtualRegistration`

```rust
/// 虚拟方法名（Godot 侧，带下划线的是 `_ready`，gdext 里注册成 `ready`）。
```

### `L465` — `struct VirtualRegistration`

```rust
/// 名字字面量 vaddr。
```

### `L467` — `struct VirtualRegistration`

```rust
/// 指令里的长度。
```

### `L469` — `struct VirtualRegistration`

```rust
/// `ClassVirtualInfo` 构造闭包。
```

### `L471` — `struct VirtualRegistration`

```rust
/// 该闭包调用的 trampoline。
```

### `L473` — `struct VirtualRegistration`

```rust
/// trampoline 通过相对槽间接调用的**实现**。
```

### `L475` — `struct VirtualRegistration`

```rust
/// 承载"实现指针"的 `R_X86_64_RELATIVE` 槽。
```

### `L479–L480` — const VIRTUALS: [VirtualRegistration; 3] = [

```rust
/// **虚拟方法 3 个**。档位：**观测**（类名 + 虚拟名对；三个 `ClassVirtualInfo`
/// 闭包在 `0x9bb530`/`0x9bb538`/`0x9bb540` 连号，由 `0x40d600` 使用）。
```

### `L511–L528` — const SIGNAL_WIRING: [(&str, &str); 3] = [

```rust
/// `ready` 里的三条信号 → 本类方法。尺寸信号来自根 Window，文本信号来自自身。档位：**观测**。
///
/// `0x4fd1b0` 里三段结构相同（`Callable::from_object_method(self, handler)` +
/// `StringName::from(signal)` + `connect`）：
///
/// | 信号 | 字面量 | 长度 | 处理函数 | 字面量 | 长度 | `ready` 内指令 |
/// |---|---|---|---|---|---|---|
/// | `size_changed` | `0x1c46d2` | 12 | `on_size_changed` | `0x1c444f` | 15 | `0x4fd1e0` / `0x4fd2a6` |
/// | `text_changed` | `0x1c430d` | 12 | `on_text_change` | `0x1c42ff` | 14 | `0x4fd2cf` / `0x4fd324` |
/// | `text_submitted` | `0x1c46de` | 14 | `on_text_submitted` | `0x1c445e` | 17 | `0x4fd34f` / `0x4fd3a4` |
///
/// Windows 2.0.60 COFF 复核（原 DLL SHA256
/// `ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8`）：
/// `ready` Windows VA `0x180041bc0` 在 `0x180041c3f` 调 `Node::get_tree`，
/// `0x180041c6f` 调 `SceneTree::get_root`，随后在 `0x180041cc0` 把根 Window 的
/// `size_changed` 接给本类 `on_size_changed`；`0x180041d40` / `0x180041dc2`
/// 才分别把自身的 `text_changed` / `text_submitted` 接给本类方法。
/// 旧版把三条都接在 LineEdit 上，由此得出的“原版信号必然失败”结论已作废。
```

### `L535` — fn handler_for_signal(signal: &str) -> Option<&'static str>

```rust
/// 信号名 → 处理函数名。
```

### `L543` — fn signal_for_handler(handler: &str) -> Option<&'static str>

```rust
/// 处理函数名 → 信号名。
```

### `L551–L562` — fn update_sizes(text: &str, input_width: f32, viewport_width: f32) -> i32

```rust
/// Windows 2.0.60 `GraphwarFunctionInput::update_sizes` 的字号计算。
///
/// **观测**：原 DLL SHA256
/// `ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8`，
/// RVA `0x35b00..0x35df0`。`0x35b5e` 读自身 LineEdit 文本，转 Rust String 后
/// 取 UTF-8 **字节数**；`0x35c34` 读自身 Control 宽度，`0x35c75` 读自身
/// `get_viewport_rect().size.x`。`0x35c9b..0x35cb3` 是截断后的 viewport 宽度
/// 整除 30，`0x35cc2` 的 f32 常量是 `0.55`（RVA `0x14c846c`，位型 `0x3f0ccccd`）。
///
/// 超宽时改用 `width / (byte_len * 0.55)` 截断到 i32；没有最小字号或留白常量。
/// `wrapping_mul` 对应原版发布构建 `0x35cb8` 的 32 位乘法。
/// 节点层把结果写到自身 `font_size` theme override（`0x35d31`）。
```

### `L573–L575`

```rust
// ---------------------------------------------------------------------------
// 3. 文本处理：唯一的一步（删空格）
// ---------------------------------------------------------------------------
```

### `L577–L583` — fn strip_spaces(text: &str) -> String

```rust
/// 原版唯一的一个字符级文本变换：**删掉所有空格**。
///
/// 证据链见模块头 §1（`0x4f28be`–`0x4f28dc` 的 `str::replace` + `0x1c44a1` = `' '`）。
/// 档位：**观测**（"被替换的是空格"是观测；"该调用作用于输入框文本"由同一函数里
/// 紧邻的文本读取支持，属**推断**）。
///
/// 注意它**只**做这一件事：不转 π、不补 `*`、不动 `\t`/`\n`、不大写转小写。
```

### `L588` — const STRIPPED_CHAR: char = ' '

```rust
/// 被替换掉的字符（`.rodata` `0x1c44a1`，1 字节）。档位：**观测**。
```

### `L591–L593`

```rust
// ---------------------------------------------------------------------------
// 4. 键盘模型。完整表和按键路径见 gui_input_key_action。
// ---------------------------------------------------------------------------
```

### `L595` — const COMPOSED_FOLDS: &[(char, char)] = CIRCUMFLEX_SUPERSCRIPT_FOLDS.split_at(28).0

```rust
/// 第一张跳转表（0x1c3d5c）的 28 个非默认分支，按 Unicode 码位排序。
```

### `L598` — fn fold_composed(c: char) -> Option<char>

```rust
/// 仅查第一张表，用于核对单个分支的 ASCII 立即数。
```

### `L603–L604` — const CARET_CHAR: char = '^'

```rust
/// `'^'`：`gui_input` 里唯一在折叠表**之前**单独判的字符。
/// 字面量 `0x1c4341`，长度 1（`0x4fef81` `mov $0x1,%edx`）。档位：**观测**。
```

### `L607` — const FOLD_TABLE_RANGE: (char, char) = ('\u

```rust
/// 跳转表覆盖的码位区间（198 项 ⇒ `0xB2..=0x177`）。档位：**观测**。
```

### `L610–L612`

```rust
// ---------------------------------------------------------------------------
// 5. 编辑操作：把"按 token"落到"按字符"
// ---------------------------------------------------------------------------
```

### `L614` — const BACKSPACE_METHOD: &str = "delete_char_at_caret"

```rust
/// 基类上"删光标前一个字符"的方法名（`.rodata` `0x1c44a2`，长度 **20**）。档位：**观测**。
```

### `L617–L620` — const REFRESH_METHOD: &str = "force_update_cb"

```rust
/// 插入文本之后触发的刷新方法名（`.rodata` `0x1c446f`，长度 **15**）。档位：**观测**。
///
/// 插入后 `0x4f4398` 取地址，`0x4f43a4` 取长度 15，`0x4f43b5` 排入延迟刷新。
/// `process` 在 `0x4fdecd` 和 `0x4fe1b5` 取同一地址，长度也都是 15。
```

### `L623–L625` — const REFRESH_PREFIX: &str = "force_update"

```rust
/// 供测试区分方法名与前缀。〔观测〕`0x4fded9` 和 `0x4fe1c1` 都把 15 写入 ECX。
/// 这两处传入完整的 [`REFRESH_METHOD`]，不能据此指认独立的 12 字节方法。
/// 地址、长度及调用目标由 `tools/function_input_oracle.py` 核验。
```

### `L628–L633` — fn delete_chars_at_caret_plan(n: usize) -> Vec<&'static str>

```rust
/// 「退格 N 次」的计划：`0x4f4410` 的循环体就是这件事，`N` 由调用者算出。
///
/// `delete_token_at_caret`（`0x4f44c0`）与 `delete_token_after_caret`（`0x4f4a60`）
/// 分别调它 4 / 5 次；`move_caret_*` 不用它。
///
/// 观测：原版回调调用次数与命中片段的字符数一致，见 function_button_truth。
```

### `L638–L642` — struct Buffer

```rust
/// 一个最小的"文本 + 光标"模型，只表达**已被观测到**的编辑语义。
///
/// 光标按 **`char` 下标**（不是字节）：`move_caret_*` 与 `delete_token_*` 都走
/// `0x3e90f0`（`str`/`String` 的字符迭代辅助），`delete_char_at_caret` 也是
/// Godot `LineEdit` 的**字符**级 API。
```

### `L650` — fn new(text: &str) -> Self
- Scope: `impl Buffer`

```rust
/// 新建，光标在开头。
```

### `L658` — fn with_caret_at_end(text: &str) -> Self
- Scope: `impl Buffer`

```rust
/// 新建，光标在末尾（`move_caret_end` 的语义）。
```

### `L665` — fn text(&self) -> String
- Scope: `impl Buffer`

```rust
/// 文本。
```

### `L670` — fn caret(&self) -> usize
- Scope: `impl Buffer`

```rust
/// 光标（`char` 下标）。
```

### `L675` — fn len(&self) -> usize
- Scope: `impl Buffer`

```rust
/// 长度（`char` 数）。
```

### `L680` — fn is_empty(&self) -> bool
- Scope: `impl Buffer`

```rust
/// 是否空。
```

### `L685` — fn move_caret_end(&mut self)
- Scope: `impl Buffer`

```rust
/// 光标移到末尾。
```

### `L690` — fn move_caret_home(&mut self)
- Scope: `impl Buffer`

```rust
/// 光标移到开头。
```

### `L695` — fn move_caret_left(&mut self, n: usize)
- Scope: `impl Buffer`

```rust
/// 光标左移 `n` 个字符（夹到 0）。
```

### `L700` — fn move_caret_right(&mut self, n: usize)
- Scope: `impl Buffer`

```rust
/// 光标右移 `n` 个字符（夹到末尾）。
```

### `L705–L707` — fn insert_text_at_caret(&mut self, text: &str)
- Scope: `impl Buffer`

```rust
/// 在光标处插入文本，**原样**（[`FN_INSERT_TEXT`] 的语义，不做任何规范化）。
///
/// 插入后光标落在插入内容之后。
```

### `L715` — fn delete_chars_at_caret(&mut self, n: usize) -> usize
- Scope: `impl Buffer`

```rust
/// 在光标前删掉 `n` 个字符（= `n` 次 `delete_char_at_caret`），返回实际删掉的个数。
```

### `L724` — fn run_plan(&mut self, plan: &[&'static str]) -> usize
- Scope: `impl Buffer`

```rust
/// 按 [`delete_chars_at_caret_plan`] 执行，便于把"计划"与"执行"对账。
```

### `L734–L736`

```rust
// ---------------------------------------------------------------------------
// 6. 提交
// ---------------------------------------------------------------------------
```

### `L738` — fn submit_intent(text: &str) -> (&'static str, &str)

```rust
/// 第一项是原生回调命令（0x4f4269），第二项仅供额外的 GDScript 信号回传。
```

### `L743–L783`

```rust
// ---------------------------------------------------------------------------
// 7. token 删除：`delete_token_at_caret` / `delete_token_after_caret`
// ---------------------------------------------------------------------------
//
// 这两个方法此前在本文件里只固定了"退格几次"（`delete_chars_at_caret_plan`），
// "token 有多长"写成**未知**（T42 的 UNKNOWNS 第 1 条）。T80 逐指令读完后**解开了**：
// 判据不是"字符类"，而是**四张写死在立即数里的字符串表**。
//
// ## `delete_token_at_caret`（`0x4f44c0`，FDE `0x4f44c0..0x4f4a5a`，`0x59a` = 1434 B）
//
// 控制流（每条都能指到地址）：
// ```text
// 4f44d8  call *0x9ba680 -> 0x89b170        ; 取节点/基类句柄
// 4f44e2  call 0x44b1c0                     ; 取「文本」那一对字（ptr,len）
// 4f44f1  lea  "upcast_ref"(0x1c41b7, 0xa)  ; 4f4505 call 0x406840 = Gd::upcast_ref 包装
// 4f450d  call *0x9bc328 -> 0x8b8560        ; caret_column()  ⇒ %eax
// 4f4513  test eax,eax ; 4f4515 js 4f4966   ; < 0 ⇒ Result::unwrap 的 Err 臂（panic）
// 4f45e9  cmp ebp,4 ; 4f45ec jbe 4f4660     ; caret <= 4 ⇒ 跳过「5 字符」这一档
// 4f461d  cmp [rsp+0x20],5 / 4f4625 exec 5  ; 与 5 字符表逐字节 xor 比较（见下表）
// 4f46a2..4f46dc  6 次 cmp dword,imm        ; 4 字符表
// 4f4753..4f4801  7 次 (word xor + byte xor) ; 3 字符表
// 4f4870..4f48ad  7 次 cmp word,imm          ; 2 字符表
// 4f46f8/4f481d/4f48d6/4f48e5  mov esi,N ; call 0x4f4410   ; 命中 ⇒ 退格 N 次
// 4f48c7  mov esi,1 ; 4f48cf call 0x4f4410 ; 全不中 ⇒ 退格 1 次（默认臂）
// ```
// 每一档的"候选"是 **caret 左侧 n 个字符**：`lea rax,[rbx-n]` + `mov [rsp+0x48],n`
// 组成一个 `Range{start,end,idx,len}` 交给 `0x3e90f0`（`str` 切片辅助），回来的是
// `(ptr,len)`；先判 `len == n`（`cmp qword [rsp+0x20],n`）再逐字节比 ⇒ 这就是
// "取左邻 n 个字符"的全部含义，**没有字符类判定**。
//
// ## `delete_token_after_caret`（`0x4f4a60`，FDE `0x4f4a60..0x4f53c5`，`0x965` = 2405 B）
//
// 同一套表，但候选是 **caret 右侧 n 个字符**，门槛是 `caret + n <= len`
// （`0x4f4b93 cmp rbx,r13 ; jb`），命中后的动作是"先把 caret 右移 n
// （`0x4f4fcf inc ebp` + `call *0x9bc318 -> 0x8b8830` = 设 caret 列），再退格 n 次"
// （`0x4f4fee call 0x4f4410`）—— 因为 `0x4f4410` 只会删 caret **左侧**。
// 右移的溢出检查逐档不同：`cmp ebp,0x7ffffffc`(+4) / `0x7ffffffd`(+3) /
// `0x7ffffffe`(+5) / `0x7ffffffb`(+2)（`0x7fffffff` 是 +1 的默认臂），正好是
// `i32::MAX - (n-1)` ⇒ 印证"右移 n"，不是"右移 1 再删 n"。
// 它的表比 at_caret **多出一组"半截 token 的后缀"**（`qrt(` / `n(` / `t(` …），
// 因为这些后缀正是把 caret 放在 token 中间时右侧看到的东西。
```

### `L785–L796` — const DELETE_TOKEN_TOKENS_AT_CARET: [(usize, &[&str]); 4] = [

```rust
/// `delete_token_at_caret`（`0x4f44c0`）的 token 表：**按长度降序**，逐条 = 立即数比较。
///
/// | n | token | 证据（`0x4f44c0` 体内的立即数） |
/// |---|---|---|
/// | 5 | `sqrt(` | `0x4f462a mov $0x74727173` + `0x4f4633 xor byte [r12+4],0x28` |
/// | 4 | `abs( sin( cos( tan( exp( sqrt` | `0x4f46a2/4f46ac/4f46b6/4f46c0/4f46ca/4f46d4` 的 `cmp dword [r12],imm` |
/// | 3 | `ln( abs sin cos tan exp sqr` | `0x4f4753..0x4f4801` 的 `xor word` + `xor byte [r12+2]` |
/// | 2 | `ln ab si co ta ex sq` | `0x4f4870..0x4f48ad` 的 `cmp word [r12],imm` |
///
/// 档位：**观测**（每个 token 都能指到一条 `cmp/xor` 指令 + 它的立即数）。
/// 语义（**推断**，理由在表里）：这些是函数名的**逐字符前缀**（`sq`/`sqr` 是
/// `sqrt` 的前缀），加上带左括号的完整形态 ⇒ 退格把"正在打的函数名"整段删掉。
```

### `L804–L810` — const DELETE_TOKEN_TOKENS_AFTER_CARET: [(usize, &[&str]); 4] = [

```rust
/// `delete_token_after_caret`（`0x4f4a60`）的 token 表。
///
/// 前四档与 [`DELETE_TOKEN_TOKENS_AT_CARET`] 同名，但**每个名字还多收"半截后缀"**：
/// 4 档 `0x4f4ca7 cmp dword,0x28747271` = `qrt(`；3 档 `0x4f4dc8 xor word,0x7271` +
/// `0x4f4dd3 xor byte [r12+2],0x74` = `qrt`，另有 `bs(`/`in(`/`os(`/`an(`/`xp(`/`rt(`；
/// 2 档 `0x4f4eed cmp word,0x286e` = `n(`，另有 `bs`/`in`/`os`/`an`/`xp`/`rt`/`s(`/`p(`/`t(`。
/// 档位：**观测**。
```

### `L822–L823` — fn substr(text: &str, start: usize, count: usize) -> String
- Scope: `impl GraphwarFunctionInput`

```rust
/// macOS 2.0.60 的 0x953b0 / 0xbd8a8。起点和长度都按 Unicode 标量计。
/// 先追加字符再减计数，初值为零时会一直取到末尾。
```

### `L830–L838` — fn token_len_at_caret(text: &str, caret: usize) -> usize

```rust
/// 光标**左侧**要一次删掉几个字符（`delete_token_at_caret` 的那个 N）。
///
/// 档位：**观测** —— 档位顺序（5→4→3→2→1）、每档的"caret 至少 n"门槛
/// （`cmp ebp,4` / `cmp ebp,2` 两处 `jbe`）与四张表全部来自指令。
///
/// * `caret >= 5` 才试 5 档；`caret >= 4` 才试 4 档（`pos > 4` 的 5 档不中时也回落试 4 档，
///   所以 4 档的实际门槛是 `caret >= 4`）；3 档 `caret >= 3`；2 档 `caret >= 2`；
/// * 全不中 ⇒ **1**（默认臂 `0x4f48c7 mov esi,1`），即使 caret 在 0 也返回 1
///   （原版由 `0x4f4410` 的循环把"无可删"吸收掉：`delete_chars_at_caret` 会夹到 0）。
```

### `L852–L858` — fn token_len_after_caret(text: &str, caret: usize) -> usize

```rust
/// 光标**右侧**要一次删掉几个字符（`delete_token_after_caret` 的那个 N）。
///
/// 档位：**观测**。与 [`token_len_at_caret`] 的差别有两处（都是指令给的）：
/// 门槛是 `caret + n <= len`（`0x4f4b93` 那一族 `cmp/jb`），表里多一组"半截后缀"。
/// `0x4f4f97` 比较的是 UTF-8 字节数，列号与下方的候选片段按字符计。
/// macOS x86_64 在 0x9383d、0x94b0b 前用同一字节数判断能否尝试 5 档。
/// 因此非 ASCII 文本末尾仍可能要求向右一列再退格，见 function_button_truth。
```

### `L876–L881` — fn delete_token_at_caret(&mut self) -> usize
- Scope: `impl Buffer`

```rust
/// `0x4f44c0 GraphwarFunctionInput::delete_token_at_caret` —— 删光标左侧的 token。
///
/// 体：`caret_column()`（`0x4f450d`，负 ⇒ `unwrap` panic）→ [`token_len_at_caret`]
/// → `N` 次退格（`0x4f4410`）。返回实际退格数。
///
/// 档位：**观测**（N 的判据 = 四张立即数表；退格 = `0x4f4410` 的循环）。
```

### `L883` — `impl Buffer > fn delete_token_at_caret(&mut self) -> usize`

```rust
// 0x4f450d call *0x9bc328 -> 0x8b8560 = caret_column()；0x4f4515 js = Err 臂
```

### `L885` — `impl Buffer > fn delete_token_at_caret(&mut self) -> usize`

```rust
// 0x4f46f8 / 0x4f481d / 0x4f48d6 / 0x4f48e5 / 0x4f48c7 五处 mov esi,N
```

### `L889–L895` — fn delete_token_after_caret(&mut self) -> usize
- Scope: `impl Buffer`

```rust
/// `0x4f4a60 GraphwarFunctionInput::delete_token_after_caret` —— 删光标右侧的 token。
///
/// 体：`caret + n <= len` 判定 → [`token_len_after_caret`] → caret 右移 `n`
/// （`0x4f4fcf inc ebp` + `call *0x9bc318 -> 0x8b8830`）→ 退格 `n` 次
/// （`0x4f4fee call 0x4f4410`，它只删左侧）。仅当列号达到字节数才会提前返回。
///
/// 档位：**观测**。
```

### `L906–L908`

```rust
// ---------------------------------------------------------------------------
// 8. 未知（写清楚缺什么）
// ---------------------------------------------------------------------------
```

### `L910` — const UNKNOWNS: [&str; 1] = [

```rust
/// 未解清单。写文档时照抄。
```

### `L981` — `mod tests > fn fold_semantics_dead_keys_and_superscripts()`

```rust
// 不在表里的一律不折（注意 π 不折：π 的规范化在解析器）
```

### `L989` — `mod tests > fn ascii_keys_are_delegated_to_the_base_class()`

```rust
// 本轮最重要的一条：ASCII 不在跳转表里（198 项只覆盖 0xB2..=0x177）
```

### `L1038` — `mod tests > fn the_only_text_transform_is_space_stripping()`

```rust
// 只吃 ASCII 空格：其它空白 / π / 运算符都不动
```

### `L1040` — `mod tests > fn the_only_text_transform_is_space_stripping()`

```rust
// pi 的规范化在解析器（MathFunction::new），不在输入框
```

### `L1067` — inline: `b.insert_text_at_caret("+1");`

```rust
// 原样插入，不做任何规范化
```

### `L1100` — fn font_size_tracks_viewport_and_shrinks_to_the_input_width()
- Scope: `mod tests`

```rust
/// Windows RVA 0x35c9b 的 /30 与 0x35cca 的超宽分支，包含不加最小字号的窄框。
```

### `L1112` — fn font_size_uses_raw_utf8_byte_length()
- Scope: `mod tests`

```rust
/// Windows 先转 Rust String 再取 len；空格和多字节字符都参加字号估算。
```

### `L1130` — `mod tests > fn signal_wiring_is_exactly_three_pairs()`

```rust
// 只取刷新方法的前缀也不应命中信号表。
```

### `L1165` — `mod tests > fn virtuals_are_ready_process_gui_input_and_point_at_the_right_impls()`

```rust
// gui_input 是唯一没有 Location 锚的实现
```

### `L1173` — inline: `assert_eq!(CLASS.len(), 21);`

```rust
// 0x1c41e1，指令立即数 0x15
```

### `L1179` — `mod tests`

```rust
// ---- token 删除（T80：`0x4f44c0` / `0x4f4a60` 的立即数表）-------------
```

### `L1181–L1184` — fn at_caret_tables_are_the_disassembly_immediates()
- Scope: `mod tests`

```rust
/// 期望值**逐条来自反汇编立即数**（不是照抄我方实现）：
/// `0x4f462a mov $0x74727173`+`xor byte[r12+4],0x28` = `sqrt(`；
/// `0x4f46a2..0x4f46d4` 六个 `cmp dword`；`0x4f4753..0x4f4801` 七组 `xor word`+`xor byte`；
/// `0x4f4870..0x4f48ad` 七个 `cmp word`。
```

### `L1198` — fn after_caret_tables_carry_the_half_token_suffixes()
- Scope: `mod tests`

```rust
/// `0x4f4ca7 cmp dword,0x28747271` = `qrt(`（4 档）；`0x4f4eed cmp word,0x286e` = `n(`（2 档）。
```

### `L1218` — fn every_at_caret_token_is_recognised_with_its_own_length()
- Scope: `mod tests`

```rust
/// 每一档的 token 都真的能命中；末尾的 caret 在末尾 ⇒ 按"最长档"命中。
```

### `L1242` — fn at_caret_default_arm_deletes_one()
- Scope: `mod tests`

```rust
/// 默认臂：`0x4f48c7 mov esi,1` —— 表外的字符只删 1 个。
```

### `L1248` — `mod tests > fn at_caret_default_arm_deletes_one()`

```rust
// 长度不够就落到更短的档：caret=3 时 "sin" 无法匹配（左边只有 3 个字符 ⇒ 恰好命中 3 档）
```

### `L1253` — fn buffer_deletes_whole_tokens_leftwards()
- Scope: `mod tests`

```rust
/// 端到端：`Buffer` 上的删除效果（`0x4f4410` 的 N 次退格）。
```

### `L1273` — fn buffer_deletes_whole_tokens_rightwards()
- Scope: `mod tests`

```rust
/// 右删：候选是 caret **右侧** n 个字符；命中后 caret 先右移 n 再退格（`0x4f4fcf`/`0x4f4fee`）。
```

### `L1276` — `mod tests > fn buffer_deletes_whole_tokens_rightwards()`

```rust
// caret 在 "s|qrt(" ⇒ 右侧 4 个字符 "qrt(" ⇒ 删 4
```

### `L1281` — `mod tests > fn buffer_deletes_whole_tokens_rightwards()`

```rust
// caret 在 "sq|rt(" ⇒ 右侧 3 个字符 "rt(" ⇒ 删 3
```

### `L1286` — `mod tests > fn buffer_deletes_whole_tokens_rightwards()`

```rust
// caret 在 "s|in(" ⇒ 右侧 3 个字符 "in(" ⇒ 删 3
```

### `L1291` — `mod tests > fn buffer_deletes_whole_tokens_rightwards()`

```rust
// 表外字符 ⇒ 删 1
```

### `L1297` — fn after_caret_at_end_is_a_noop()
- Scope: `mod tests`

```rust
/// caret 已在末尾 ⇒ 原版在 `0x4f4f97 cmp rbx,r14 ; jbe` 直接结束，什么都不删。
```

### `L1307–L1309` — mod node_class

```rust
// ===========================================================================
// 原版方法体：原版 `GraphwarFunctionInput` 的 gdext 节点类（`LineEdit` 子类）（T57 从 `src/graphwar_function_input.rs` 搬回）
// ===========================================================================
```

### `L1387–L1388` — struct GraphwarFunctionInput
- Scope: `mod node_class`

```rust
/// Linux 2.0.60 0x4f2304..0x4f2478 与 0x4fd7da..0x4fe429。字段名按读写用途推断。
/// 文字和光标属于 LineEdit。+0/+0x18 在首次刷新时查找，并由偏移标签决定是否重试。
```

### `L1501` — fn cache_controls(&mut self)
- Scope: `mod node_class > impl GraphwarFunctionInput`

```rust
// 0x4f231f。两次从根窗口搜索。只有标签命中才在这里额外更新一次字号。
```

### `L1516` — fn sync_fx_button(&mut self, mode: FunctionMode, root: &GraphwarRootNode) -> bool
- Scope: `mod node_class > impl GraphwarFunctionInput`

```rust
// 0x4fe1ea..0x4fe429。未查到按钮时不记模式。取贴图失败也走到模式写回。
```

### `L1577` — fn process(&mut self, _delta: f64)
- Scope: `mod node_class > impl ILineEdit for GraphwarFunctionInput`

```rust
/// 0x4fd4a0。本地回合持续编辑时不覆盖输入，刷新只由文本变化和换回合触发。
```

### `L1584` — `mod node_class > impl ILineEdit for GraphwarFunctionInput > fn process(&mut self, _delta: f64)`

```rust
// 0x4fd647 检查当前客户端。每次从本轮士兵表重选，绘制层的上一发不参与。
```

### `L1603` — `mod node_class > impl ILineEdit for GraphwarFunctionInput > fn process(&mut self, _delta: f64)`

```rust
// 0x4fe21d 在焦点和文本操作之后读取模式。
```

### `L1615` — fn gui_input(&mut self, event: Gd<InputEvent>)
- Scope: `mod node_class > impl ILineEdit for GraphwarFunctionInput`

```rust
/// 活体按键拦截：采用完整 43 项脱字符/上标表与死键脱字符判定，不处理上下方向键历史浏览。
```

### `L1637–L1638` — impl crate::function_button_manager::FunctionButtonInput for Gd<GraphwarFunctionInput>
- Scope: `mod node_class`

```rust
// 0x3f06b0 borrows the input only for the eight editing branches. The
// deferred calls must outlive the mutable Gd guard (text_changed can reenter).
```

### `L1657` — fn clear(&mut self)
- Scope: `mod node_class > impl GraphwarFunctionInput`

```rust
/// 0x4f53d0。
```

### `L1662` — fn insert_text_at_caret(&mut self, text: &str)
- Scope: `mod node_class > impl GraphwarFunctionInput`

```rust
/// 0x4f4320。先调 LineEdit，再排入刷新。
```

### `L1667` — fn delete_chars_at_caret(&mut self, n: usize)
- Scope: `mod node_class > impl GraphwarFunctionInput`

```rust
/// 0x4f4410。每个字符各占一次调用，光标在开头也不跳过。
```

### `L1674` — fn delete_token_at_caret(&mut self)
- Scope: `mod node_class > impl GraphwarFunctionInput`

```rust
/// 0x4f44c0。
```

### `L1681` — fn delete_token_after_caret(&mut self)
- Scope: `mod node_class > impl GraphwarFunctionInput`

```rust
/// 0x4f4a60。先移动，再交给延迟退格循环。
```

### `L1691` — fn move_caret_left(&mut self)
- Scope: `mod node_class > impl GraphwarFunctionInput`

```rust
/// 0x4f3210。
```

### `L1700` — fn move_caret_right(&mut self)
- Scope: `mod node_class > impl GraphwarFunctionInput`

```rust
/// 0x4f3910。在末尾仍请求下一列，由 LineEdit 限定实际列号。
```

### `L1707` — fn move_caret_home(&mut self)
- Scope: `mod node_class > impl GraphwarFunctionInput`

```rust
/// 0x4f31a0。
```

### `L1712` — fn set_update_callback(&mut self, callback: Box<dyn FnMut(&str)>)
- Scope: `mod node_class > impl GraphwarFunctionInput`

```rust
/// Windows COFF RVA 0x38220。替换 +0x58/+0x60 的唯一回调。
```

### `L1720` — fn expression_changed(expression: GString)
- Scope: `mod node_class > impl GraphwarFunctionInput`

```rust
/// **机制 1**：自造的、带参数信号（去空格之后的表达式）。
```

### `L1725` — fn function_submitted(text: GString)
- Scope: `mod node_class > impl GraphwarFunctionInput`

```rust
/// **机制 1**：自造的、带参数信号（提交的文本，**原样**）。
```

### `L1730–L1733` — fn on_text_change(&mut self, _text: GString)
- Scope: `mod node_class > impl GraphwarFunctionInput`

```rust
/// 原版 `on_text_change`（导出方法，`0x1c42ff` 那个名字）：传入文本不参与计算。
///
/// 参数是 `text_changed(new_text)` 的那一个 `String` —— `Callable::from_object_method`
/// 会按注册的元数（1）传参，多一个少一个都是错。
```

### `L1738` — `mod node_class > impl GraphwarFunctionInput > fn on_text_change(&mut self, _text: GString)`

```rust
// Windows RVA 0x35ffa → force_update_cb → 0x36964 → update_sizes。
```

### `L1742` — fn on_size_changed(&mut self)
- Scope: `mod node_class > impl GraphwarFunctionInput`

```rust
/// 根 Window 的 `size_changed` 回调，无参数。
```

### `L1750` — fn set_button_callback(&mut self, callback: Box<dyn FnMut(&str)>)
- Scope: `mod node_class > impl GraphwarFunctionInput`

```rust
/// Windows COFF RVA 0x38190。替换 +0x68/+0x70 的唯一回调。
```

### `L1755` — fn move_caret_end(&mut self)
- Scope: `mod node_class > impl GraphwarFunctionInput`

```rust
/// 0x4f2010 将光标移至当前文本末尾（含只读回放态）。
```

### `L1761–L1762` — fn on_text_submitted(&mut self, _text: GString)
- Scope: `mod node_class > impl GraphwarFunctionInput`

```rust
/// 0x4f4250 仅发送命令名，之后以默认参数调用 Control.grab_focus。
/// 额外的 GDScript 观察接口仍可看到 text_submitted 的参数。
```

### `L1771` — fn force_update_cb(&mut self)
- Scope: `mod node_class > impl GraphwarFunctionInput`

```rust
/// 0x4f2200。更新回调先收到原文，偏移计算会重新读取编辑框。
```

### `L1798` — fn update_sizes(&mut self)
- Scope: `mod node_class > impl GraphwarFunctionInput`

```rust
/// 尺寸、viewport 和字号 override 的接收者都是自身。
```

### `L1804` — `mod node_class > impl GraphwarFunctionInput > fn update_sizes(&mut self)`

```rust
// Linux 0x4f1c57 → 0x4f1c97 也会写 0，清掉之前的正字号。
```

### `L1813–L1815` — mod tests
- Scope: `mod node_class`

```rust
// ---------------------------------------------------------------------------
// 单测（**不碰引擎**）
// ---------------------------------------------------------------------------
```

### `L1821` — fn ready_wiring_pairs_are_the_original_three()
- Scope: `mod node_class > mod tests`

```rust
/// `ready` 接的是原版那三对，而且**信号名与处理函数名不同名**（与 GraphwarButton 对照）。
```

### `L1839` — fn the_only_preprocessing_is_space_stripping()
- Scope: `mod node_class > mod tests`

```rust
/// 纯逻辑只移除 ASCII 空格。
```

### `L1843` — `mod node_class > mod tests > fn the_only_preprocessing_is_space_stripping()`

```rust
// 不转 π、不小写、不动其它空白 —— 那都在解析器里。
```

### `L1857` — fn signal_retains_the_submitted_text()
- Scope: `mod node_class > mod tests`

```rust
/// 提交路径不改写文本（本类的 `on_text_submitted` 就是照这一条写的）。
```

### `L1868–L1870`

```rust
// ---------------------------------------------------------------------------
// `clear`（Android 0x44daec，Linux 0x4f53d0）
// ---------------------------------------------------------------------------
```

### `L1872–L1877` — const CLEAR_METHOD: &str = "clear"

```rust
/// `clear` 推迟调用的**方法名**：`"clear"`（5 字节）。
///
/// 档位：**观测** —— `0x44db0c adrp 0x19d000 + 0x44db10 add #0xe23` = `.rodata 0x19de23`，
/// 那条串正是 `"clear"`（紧跟其后的字节是 `"FacesVbox"`）；长度实参
/// `0x44db18 mov w2,#0xa` 是 `RawGd::check_rtti` 的类名长度 10，**不是**方法名长度 ——
/// 方法名的 `(ptr,len)` 由 `0x44db20/0x44db24` 那一对重新取址后传给 `call_deferred`。
```

### `L1880–L1896` — fn clear() -> &'static str

```rust
/// `GraphwarFunctionInput::clear`（arm64 **`0x44daec`** / **140** B）：
/// **不是**"清空自己的缓冲区"，而是 `Object::call_deferred("clear")`。
///
/// 逐条指令：
///
/// ```text
/// 0x44db08  bl WithBaseField::base_mut            ; 取基类对象（Node）
/// 0x44db1c  bl RawGd::check_rtti("upcast_ref")    ; 0x44db18 mov w2,#0xa
/// 0x44db20  adrp 0x19d000 + #0xe23 = 0x19de23     ; = "clear"
/// 0x44db3c  bl Object::call_deferred              ; 0x44db30 mov w2,#0x5（方法名长度 5）
/// 0x44db4c  bl InaccessibleGuard::drop            ; 借用守卫收尾
/// ```
///
/// ⇒ 语义 = **把"清空"推迟到主循环**（Godot 的 `call_deferred`），而不是同步清。
/// `GwFunctionEdit` 桥接的同步 `Buffer` 清空只用于离线和脚本测试。
///
/// 返回方法名供离线测试检查。真正的 `call_deferred` 由 Rust 节点层发起。
```

### `L1901–L1903`

```rust
// ---------------------------------------------------------------------------
// 活体纯 Rust 内核与 FunctionInputHost（Wave 4 Slice 2：三平台逐位复原）
// ---------------------------------------------------------------------------
```

### `L1905` — const OFFSET_SCIENTIFIC_THRESHOLD: f64 = 100_000.0

```rust
/// `OffsetLabel` 切换科学计数法的绝对值阈值（严格大于十万切换为 `{:.1e}`）。
```

### `L1908` — const OFFSET_EMPTY_TEXT: &str = " "

```rust
/// 微分方程模式 / 无队伍 / 无坐标时 `OffsetLabel` 显示的单空格占位文本。
```

### `L1911` — const OFFSET_LABEL_NODE_NAME: &str = "OffsetLabel"

```rust
/// `OffsetLabel` 节点名（在 `force_update_cb` 中按名懒绑定）。
```

### `L1914` — const FX_BUTTON_NODE_NAME: &str = "FxTextureButton"

```rust
/// `FxTextureButton` 节点名（在 `process` 中按 `FunctionMode` 同步图标）。
```

### `L1917` — const FONT_SIZE_VIEWPORT_DIVISOR: i32 = 30

```rust
/// `update_sizes` 使用的视口宽度除数。
```

### `L1920` — const FONT_SIZE_CHAR_WIDTH_FACTOR: f32 = 0.55

```rust
/// `update_sizes` 使用的单字符宽度估算系数。
```

### `L1923` — const KEY_LABEL_CARET: u32 = CARET_CHAR as u32

```rust
/// `gui_input` 中死键脱字符的 `key_label` 码位（ASCII 94 = `'^'`）。
```

### `L1926–L1927` — const HAS_ARROW_KEY_HISTORY_NAVIGATION: bool = false

```rust
/// C-07 上下方向键历史浏览的逐位核实结论：`GraphwarFunctionInput` 不处理上下键，
/// 且全类对 `FunctionHistoryRecorder` 零引用。
```

### `L1930–L1932` — const CIRCUMFLEX_SUPERSCRIPT_FOLDS: [(char, char); 43] = [

```rust
/// `gui_input` 的完整 43 项死键合成 / Unicode 上标映射表（Linux 与 Windows 逐位一致）：
/// 28 项拉丁脱字符/上标表 1 + 12 项 Unicode 上标表 2 + 3 项直接比较字符（`˙` / `Ẑ` / `ẑ`）。
/// 命中任意项后按模板 `"^{}"` 格式化为 `"^<ascii>"` 插入光标处并 `accept_event()`。
```

### `L1934`

```rust
// 表 1（28 项）
```

### `L1935` — inline: `('\u{00b2}', '2'),`

```rust
// ²
```

### `L1936` — inline: `('\u{00b3}', '3'),`

```rust
// ³
```

### `L1937` — inline: `('\u{00b7}', '.'),`

```rust
// ·
```

### `L1938` — inline: `('\u{00b9}', '1'),`

```rust
// ¹
```

### `L1939` — inline: `('\u{00c2}', 'A'),`

```rust
// Â
```

### `L1940` — inline: `('\u{00ca}', 'E'),`

```rust
// Ê
```

### `L1941` — inline: `('\u{00ce}', 'I'),`

```rust
// Î
```

### `L1942` — inline: `('\u{00d4}', 'O'),`

```rust
// Ô
```

### `L1943` — inline: `('\u{00db}', 'U'),`

```rust
// Û
```

### `L1944` — inline: `('\u{00e2}', 'a'),`

```rust
// â
```

### `L1945` — inline: `('\u{00ea}', 'e'),`

```rust
// ê
```

### `L1946` — inline: `('\u{00ee}', 'i'),`

```rust
// î
```

### `L1947` — inline: `('\u{00f4}', 'o'),`

```rust
// ô
```

### `L1948` — inline: `('\u{00fb}', 'u'),`

```rust
// û
```

### `L1949` — inline: `('\u{0108}', 'C'),`

```rust
// Ĉ
```

### `L1950` — inline: `('\u{0109}', 'c'),`

```rust
// ĉ
```

### `L1951` — inline: `('\u{011c}', 'G'),`

```rust
// Ĝ
```

### `L1952` — inline: `('\u{011d}', 'g'),`

```rust
// ĝ
```

### `L1953` — inline: `('\u{0124}', 'H'),`

```rust
// Ĥ
```

### `L1954` — inline: `('\u{0125}', 'h'),`

```rust
// ĥ
```

### `L1955` — inline: `('\u{0134}', 'J'),`

```rust
// Ĵ
```

### `L1956` — inline: `('\u{0135}', 'j'),`

```rust
// ĵ
```

### `L1957` — inline: `('\u{015c}', 'S'),`

```rust
// Ŝ
```

### `L1958` — inline: `('\u{015d}', 's'),`

```rust
// ŝ
```

### `L1959` — inline: `('\u{0174}', 'W'),`

```rust
// Ŵ
```

### `L1960` — inline: `('\u{0175}', 'w'),`

```rust
// ŵ
```

### `L1961` — inline: `('\u{0176}', 'Y'),`

```rust
// Ŷ
```

### `L1962` — inline: `('\u{0177}', 'y'),`

```rust
// ŷ
```

### `L1963`

```rust
// 表 2（12 项）
```

### `L1964` — inline: `('\u{2070}', '0'),`

```rust
// ⁰
```

### `L1965` — inline: `('\u{2074}', '4'),`

```rust
// ⁴
```

### `L1966` — inline: `('\u{2075}', '5'),`

```rust
// ⁵
```

### `L1967` — inline: `('\u{2076}', '6'),`

```rust
// ⁶
```

### `L1968` — inline: `('\u{2077}', '7'),`

```rust
// ⁷
```

### `L1969` — inline: `('\u{2078}', '8'),`

```rust
// ⁸
```

### `L1970` — inline: `('\u{2079}', '9'),`

```rust
// ⁹
```

### `L1971` — inline: `('\u{207a}', '+'),`

```rust
// ⁺
```

### `L1972` — inline: `('\u{207b}', '-'),`

```rust
// ⁻
```

### `L1973` — inline: `('\u{207c}', '='),`

```rust
// ⁼
```

### `L1974` — inline: `('\u{207d}', '('),`

```rust
// ⁽
```

### `L1975` — inline: `('\u{207e}', ')'),`

```rust
// ⁾
```

### `L1976`

```rust
// 直接比较（3 项）
```

### `L1977` — inline: `('\u{02d9}', '.'),`

```rust
// ˙
```

### `L1978` — inline: `('\u{1e90}', 'Z'),`

```rust
// Ẑ
```

### `L1979` — inline: `('\u{1e91}', 'z'),`

```rust
// ẑ
```

### `L1982` — fn fold_circumflex_or_superscript(c: char) -> Option<char>

```rust
/// 查询 43 项完整脱字符/上标表。
```

### `L1990–L1994` — fn gui_input_key_action(

```rust
/// 原版 `GraphwarFunctionInput::gui_input` 的按键判定，观测见 function_input_truth.jsonl。
/// - 未按下或回声按键直接忽略（`None`）；
/// - `key_label == '^'` 且 `unicode == 0`（死键脱字符）返回 `Some("^")`；
/// - 其余按 `char::from_u32(unicode)` 查 43 项表，命中返回 `Some("^<ascii>")`；
/// - 未命中（含上下方向键与普通 ASCII）返回 `None`，交由基类 `LineEdit` 处理。
```

### `L2004–L2005` — fn read_key(

```rust
// 0x4fee86..0x4fef23. The dead-key guard reads Unicode only for label 94.
// A nonzero value there falls through to a second get_unicode call.
```

### `L2022–L2026` — fn format_offset_label(

```rust
/// 原版 `GraphwarFunctionInput::force_update_cb` 的 `OffsetLabel` 完整格式化公式：
/// - `DiffEqFunction`、无队伍（`None`）或无坐标（`None`）时恒返回单空格 `" "`；
/// - 否则调用 `GraphwarShotCalculator::calculate_function_offset_str(text, &[pos.x, pos.y], team == Team2)`；
/// - 去掉空格后尝试解析为 `f64`，若 `|v| > 100_000.0` 则改写为 `" - {:.1e}"` / `" + {:.1e}"`；
/// - 最终总是追加一个尾随空格 `' '`。
```

### `L2054` — struct FunctionInputForceUpdateContext<'a>

```rust
/// `FunctionInputCore::force_update_cb` 所需的活体上下文。
```

### `L2065` — struct FunctionInputProcessContext<'a>

```rust
/// `FunctionInputCore::process` 所需的活体管理器上下文。
```

### `L2067` — `struct FunctionInputProcessContext<'a>`

```rust
/// 当前游戏状态判别值（`2` = `WaitingForFunctions`）。
```

### `L2078` — trait FunctionInputHost

```rust
/// `FunctionInputCore` 面向引擎（或测试记录器）的宿主接缝。
```

### `L2098` — fn insert_and_refresh(host: &mut dyn FunctionInputHost, text: &str)

```rust
/// 0x4f4320. Both keyboard paths insert immediately and queue the refresh.
```

### `L2104–L2105` — fn select_input_soldier(

```rust
/// 0x4fd7f3 清空活动编号。只有 0x4fd960 查到士兵归属才写入 +0x30/+0x34。
/// 第一名本地非电脑玩家命中时退出，否则取最后一名有归属的士兵供旁观。
```

### `L2123` — fn live_input_turn(

```rust
/// 0x4fd67f..0x4fd79b 的五个模块。局面状态只决定本地输入的换回合操作。
```

### `L2141–L2142` — fn process_turn(

```rust
/// 0x4fde93 / 0x4fe112 两处 set_editable(false) 分别通向只读和本地新回合。
/// 0x4fe615 / 0x4fe65d 在文字相同时跳过 set_text，保留后续的焦点和刷新操作。
```

### `L2179–L2181` — struct FunctionInputCore

```rust
/// 原版 `GraphwarFunctionInput` 的活体纯 Rust 内核。
///
/// 宿主事件、偏移标签与输入目标的可独立测试路径。原版联机观测见 input_room_live.jsonl。
```

### `L2191` — fn new() -> Self
- Scope: `impl FunctionInputCore`

```rust
/// 构造空状态。
```

### `L2196` — fn ready(
- Scope: `impl FunctionInputCore`

```rust
/// 原版 `ready`：连接根窗口 `size_changed`、立即计算字号、连接自身 `text_changed` 与 `text_submitted`。
```

### `L2209` — fn on_size_changed(
- Scope: `impl FunctionInputCore`

```rust
/// 原版 `on_size_changed`：直接调用 `update_sizes`。
```

### `L2219` — fn apply_update_sizes(
- Scope: `impl FunctionInputCore`

```rust
/// 原版 `update_sizes`：按当前文本 UTF-8 字节数、控件宽度与视口宽度计算并写入 `font_size`。
```

### `L2233` — fn on_text_change(
- Scope: `impl FunctionInputCore`

```rust
/// 原版 `on_text_change`：直接转交 `force_update_cb`。
```

### `L2242` — fn on_text_submitted(&mut self, text: &str, host: &mut dyn FunctionInputHost)
- Scope: `impl FunctionInputCore`

```rust
/// 原版 0x4f4250 只传命令名，随后调用 `grab_focus()`。
```

### `L2248` — fn force_update_cb(
- Scope: `impl FunctionInputCore`

```rust
/// 原版 `force_update_cb`：触发更新回调、按当前士兵位置/队伍/函数模式刷新 `OffsetLabel`，再刷新字号。
```

### `L2274–L2275` — fn process(
- Scope: `impl FunctionInputCore`

```rust
/// 先按士兵归属选取输入目标，按本地新回合或只读路径更新文本和焦点。
/// 最后按模式更新图标。只读且无目标时，保留原文并跳过延迟刷新。
```

### `L2295` — fn gui_input(
- Scope: `impl FunctionInputCore`

```rust
/// 原版 `gui_input`：死键 `'^'` 或 43 项脱字符/上标字符命中时插入并 `call_deferred("force_update_cb")` + `accept_event()`。
```
